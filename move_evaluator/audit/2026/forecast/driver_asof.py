"""Runs INSIDE a sandbox copy (see sandbox.py). Re-creates the forecast as of
a past date with network refresh disabled, and dumps everything the audit
needs: deterministic standings, ROS team lines, and Monte Carlo draws."""
import json
import sys
import warnings
from datetime import date
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
args = json.loads((HERE / "_audit_args.json").read_text())

import projections  # noqa: E402
import season_forecast as sf  # noqa: E402
from sgp_engine import load_or_compute_denominators  # noqa: E402

projections._refresh_steamer_ros_if_stale = lambda *a, **k: None
asof = date.fromisoformat(args["asof"])
_orig = sf._season_elapsed_fraction
sf._season_elapsed_fraction = lambda year, today=None: _orig(year, today=asof)

rosters = sf.load_fantasy_rosters(2026)
hints = sf.load_roster_hints(2026)
denoms = load_or_compute_denominators()
unmatched = []

if args["mode"] == "ytd_ros":
    actual = sf.load_actual_team_categories(2026)
    bat = projections._true_ros_batting()
    pit = projections._true_ros_pitching()
    frac = sf._season_elapsed_fraction(2026)
    ros = sf.build_team_stat_lines(rosters, bat, pit, include_injuries=True,
                                   injury_window_fraction=max(1 - frac, 0.02),
                                   injury_comp_share=1.0, roster_hints=hints,
                                   unmatched_out=unmatched)
    team_stats = sf.combine_actual_and_ros(actual, ros, frac)
else:  # preseason full-season projections
    bat = projections.get_blended_batting()
    pit = projections.get_blended_pitching()
    if args.get("fix_ab"):
        # apply_pa_adjustment rescales H but not AB; restore AB = H / AVG
        ok = (bat["avg"] > 0) & bat["h"].notna()
        bat.loc[ok, "ab"] = (bat.loc[ok, "h"] / bat.loc[ok, "avg"]).round(0)
    frac = 0.0
    actual = None
    ros = sf.build_team_stat_lines(rosters, bat, pit, include_injuries=True,
                                   injury_window_fraction=1.0, injury_comp_share=1.0,
                                   roster_hints=hints, unmatched_out=unmatched)
    team_stats = ros

det = sf.compute_forecast_standings(team_stats, denoms)
teams = list(team_stats.keys())


def sim(**kw):
    tab, meta = sf.simulate_forecast_standings(team_stats, n_draws=args.get("n_draws", 2000),
                                               seed=7, deterministic=det, return_draws=True, **kw)
    tot = meta["total_points_draws"]
    rk = meta["rank_draws"]
    qs = [5, 10, 25, 50, 75, 90, 95]
    return {
        "teams": teams,
        "quantiles": {t: {str(q): float(np.percentile(tot[:, i], q)) for q in qs}
                      for i, t in enumerate(teams)},
        "mean": {t: float(tot[:, i].mean()) for i, t in enumerate(teams)},
        "sd": {t: float(tot[:, i].std()) for i, t in enumerate(teams)},
        "p_first": {t: float((rk[:, i] == 1).mean()) for i, t in enumerate(teams)},
        "mean_rank": {t: float(rk[:, i].mean()) for i, t in enumerate(teams)},
        "cat_sd": {c: {t: float(np.nanstd(meta["category_draws"][c][:, i]))
                       for i, t in enumerate(teams)} for c in sf.BATTING_CATS + sf.PITCHING_CATS},
        "injury": {k: v for k, v in (meta.get("injury_model") or {}).items()
                   if isinstance(v, (int, float, str, bool, type(None)))},
        "sigma_f": meta["factor_noise"]["sigma_f"],
    }


variants = {"full": sim()}
if args.get("ablations"):
    variants["no_injuries"] = sim(injuries=False)
    variants["no_factor"] = sim(factor_noise=False)
    variants["no_bench"] = sim(bench_aware=False)

clean = {t: {k: (v if not isinstance(v, (np.floating, np.integer)) else float(v))
             for k, v in s.items() if not k.startswith("_inj_") and not isinstance(v, (dict, list))}
         for t, s in team_stats.items()}
ros_clean = {t: {k: float(v) for k, v in s.items() if isinstance(v, (int, float)) and not k.startswith("_var_")}
             for t, s in ros.items()}
out = {
    "asof": args["asof"], "mode": args["mode"], "elapsed": frac,
    "deterministic": det[["team", "proj_rank", "total_points"] + sf.BATTING_CATS + sf.PITCHING_CATS]
    .to_dict(orient="records"),
    "team_stats": clean, "ros_lines": ros_clean, "actual_cats": actual,
    "unmatched": unmatched, "roster_sizes": {t: len(v) for t, v in rosters.items()},
    "variants": variants,
}
(HERE / "_audit_out.json").write_text(json.dumps(out, default=float))
print("ok")
