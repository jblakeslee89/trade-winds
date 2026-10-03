"""Questions 4, 5 and 7: re-run the forecast (and the ABM) as of past dates in
sandbox copies, then score uncertainty, the ABM, and the preseason forecast."""
from __future__ import annotations

import collections
import json
from datetime import datetime

import numpy as np
import pandas as pd

import rosters_asof as ra
import sandbox
from common import (CATS, COUNT_CATS, TABLE_DIR, load_final, load_snapshots,
                    md_table, roto_points, spearman)

CODE = "136ba00"   # end-of-season code (what would run in 2027)
ASOF_RUNS = [  # (label, data commit, roster cutoff, as-of date)
    ("jul01", "d92fbd9", datetime(2026, 7, 1, 14, 0), "2026-07-01"),
    ("jul04", "e1786a1", datetime(2026, 7, 4, 11, 13), "2026-07-04"),
]
PRESEASON_DATA = "2ea832b"
ALIASES = {"Joseph Ortiz": "Joey Ortiz", "Michael Burrows": "Mike Burrows"}
CHAMP = "Trade Winds"


def _rosters(cut):
    return {t: list(v.values()) for t, v in ra.rosters_asof(cut).items()}


def interval_coverage(var: dict, final: pd.Series) -> dict:
    q = var["quantiles"]
    out = {}
    for lo, hi, name in (("25", "75", "50%"), ("10", "90", "80%"), ("5", "95", "90%")):
        inside = [q[t][lo] <= final[t] <= q[t][hi] for t in final.index]
        out[f"cover {name}"] = f"{sum(inside)}/{len(inside)}"
    # Brier over the 12-way title outcome, and for the champion alone
    pf = pd.Series(var["p_first"])
    out["p_first champ"] = pf[CHAMP]
    out["brier title (12-way)"] = float(sum((pf[t] - (t == CHAMP)) ** 2 for t in final.index))
    out["mean MC sd (pts)"] = float(np.mean(list(var["sd"].values())))
    mean = pd.Series(var["mean"])
    out["MAE of MC mean"] = float((mean - final).abs().mean())
    out["RMSE of MC mean"] = float(np.sqrt(((mean - final) ** 2).mean()))
    z = (final - mean) / pd.Series(var["sd"])
    out["sd of z"] = float(z.std())
    return out


def asof_runs(final_pts, final_cats):
    fp = pd.Series(final_pts)
    snaps = {s["_date"].isoformat(): s for s in load_snapshots() if s["_primary"]}
    cov_rows, det_rows, ros_rows, per_team = [], [], [], []
    outs = {}
    for label, commit, cut, asof in ASOF_RUNS:
        me = sandbox.build(label, CODE, commit, _rosters(cut), ALIASES)
        o = sandbox.run_driver(me, {"asof": asof, "mode": "ytd_ros", "n_draws": 2000,
                                    "ablations": True})
        outs[label] = o
        det = pd.Series({d["team"]: d["total_points"] for d in o["deterministic"]})
        det_rows.append({"run": label, "det MAE": (det - fp).abs().mean(),
                         "det RMSE": float(np.sqrt(((det - fp) ** 2).mean())),
                         "det rho": spearman(det, fp),
                         "MC-mean MAE": (pd.Series(o["variants"]["full"]["mean"]) - fp).abs().mean(),
                         "unmatched": len(o["unmatched"]),
                         "matches snapshot": _snapshot_match(o, snaps.get(asof))})
        for vname, var in o["variants"].items():
            r = {"run": label, "variant": vname, "sigma_f": var["sigma_f"]}
            r.update(interval_coverage(var, fp))
            cov_rows.append(r)
        full = o["variants"]["full"]
        for t in fp.index:
            q = full["quantiles"][t]
            per_team.append({"run": label, "team": t, "final": fp[t], "det": det[t],
                             "mc_mean": full["mean"][t], "p10": q["10"], "p90": q["90"],
                             "p_first": full["p_first"][t],
                             "inside80": q["10"] <= fp[t] <= q["90"]})
        # ROS realization: realized ROS = final - banked; projected = ROS line
        act = pd.DataFrame(o["actual_cats"]).T
        ros = pd.DataFrame(o["ros_lines"]).T
        for c in COUNT_CATS:
            proj = ros[c].reindex(fp.index)
            real = (final_cats[c] - act[c]).reindex(fp.index)
            ros_rows.append({"run": label, "cat": c, "proj ROS (league)": proj.sum(),
                             "realized ROS (league)": real.sum(),
                             "realized / proj": real.sum() / proj.sum(),
                             "team-level corr": float(np.corrcoef(proj, real)[0, 1]),
                             "team MAE": float((proj - real).abs().mean())})
    return (pd.DataFrame(cov_rows), pd.DataFrame(det_rows), pd.DataFrame(ros_rows),
            pd.DataFrame(per_team), outs)


def _snapshot_match(o, snap) -> str:
    if snap is None:
        return "no snapshot that day"
    sc = snap["_proj_cats"]
    rc = pd.DataFrame({d["team"]: d for d in o["deterministic"]}).T[CATS].astype(float)
    diff = (rc - sc.loc[rc.index]).abs()
    tol = pd.Series({c: (0.0006 if c in ("avg", "era", "whip") else 0.11) for c in CATS})
    ok = (diff <= tol).all(axis=1)
    return f"{int(ok.sum())}/12 teams identical" + ("" if ok.all() else
                                                     f" (off: {', '.join(ok[~ok].index)})")


def budgets_asof(cut: datetime, teams) -> dict:
    spent, total = collections.Counter(), collections.Counter()
    for t in ra.load_transactions():
        for p in t["players"]:
            if p["action_type"] == "Add" and p.get("units_bid"):
                total[t["team"]] += float(p["units_bid"])
                if t["date_dt"] <= cut.isoformat():
                    spent[t["team"]] += float(p["units_bid"])
    # units bought via trade show up as season spend above 100
    return {t: max(0.0, 100 + max(0.0, total[t] - 100) - spent[t]) for t in teams}


def abm_compare(final_pts, static_out):
    fp = pd.Series(final_pts)
    label, commit, cut, asof = ASOF_RUNS[1]
    r = _rosters(cut)
    me = sandbox.build("abm_" + label, CODE, commit, r, ALIASES)
    o = sandbox.run_driver(me, {"asof": asof, "budgets": budgets_asof(cut, r), "n": 300},
                           driver="driver_abm.py", timeout=3600)
    rows = []
    det = pd.Series({d["team"]: d["total_points"] for d in static_out["deterministic"]})
    rows.append({"model": "static forecast, deterministic table", "MAE": (det - fp).abs().mean(),
                 "rho": spearman(det, fp), "P(1st) champ": np.nan, "brier title": np.nan})
    full = static_out["variants"]["full"]
    mc = pd.Series(full["mean"])
    pf = pd.Series(full["p_first"])
    rows.append({"model": "static forecast, Monte Carlo mean", "MAE": (mc - fp).abs().mean(),
                 "rho": spearman(mc, fp), "P(1st) champ": pf[CHAMP],
                 "brier title": float(sum((pf[t] - (t == CHAMP)) ** 2 for t in fp.index))})
    names = {"abm_static": "ABM inputs, static MC (ablation)",
             "abm_no_trades": "ABM, FAAB bots, no trades",
             "abm_trades": "ABM, FAAB bots + trade market"}
    for k, nm in names.items():
        v = o[k]
        e = pd.Series(v["exp_pts"], index=v["teams"])
        p = pd.Series(v["p_first"], index=v["teams"])
        rows.append({"model": nm, "MAE": (e - fp).abs().mean(), "rho": spearman(e, fp),
                     "P(1st) champ": p[CHAMP],
                     "brier title": float(sum((p[t] - (t == CHAMP)) ** 2 for t in fp.index))})
    snap = [s for s in load_snapshots() if s["_date"].isoformat() == asof and s["_primary"]][0]
    lp = pd.Series(snap["_live_pts"])
    rows.append({"model": "carry-forward standings (Jul 4)", "MAE": (lp - fp).abs().mean(),
                 "rho": spearman(lp, fp), "P(1st) champ": np.nan, "brier title": np.nan})
    return pd.DataFrame(rows), o


def preseason(final_pts, final_cats):
    fp = pd.Series(final_pts)
    rep, best = ra.validate_draft_reconstruction()
    me = sandbox.build("preseason", CODE, PRESEASON_DATA, best, ALIASES)
    spread = final_cats.max() - final_cats.min()
    rows, cat_rows, teams_out, summary = [], [], None, {}
    for fix in (False, True):
        tag = "AB fixed" if fix else "as built"
        o = sandbox.run_driver(me, {"asof": "2026-03-27", "mode": "preseason",
                                    "n_draws": 2000, "fix_ab": fix})
        det = pd.Series({d["team"]: d["total_points"] for d in o["deterministic"]})
        cats = pd.DataFrame({d["team"]: d for d in o["deterministic"]}).T[CATS].astype(float)
        full = o["variants"]["full"]
        mc = pd.Series(full["mean"])
        pf = pd.Series(full["p_first"])
        for nm, ser in (("deterministic", det), ("MC mean", mc)):
            rows.append({"method": f"preseason forecast, {tag}, {nm}",
                         "MAE": (ser - fp).abs().mean(), "rho": spearman(ser, fp),
                         "champ proj rank": int(ser.rank(ascending=False, method="min")[CHAMP]),
                         "P(1st) champ": pf[CHAMP],
                         "brier title": float(sum((pf[t] - (t == CHAMP)) ** 2 for t in fp.index))})
        cat_rows.append({"metric": f"MAE % of spread ({tag})",
                         **{c: 100 * (cats[c] - final_cats[c]).abs().mean() / spread[c] for c in CATS}})
        cat_rows.append({"metric": f"league total proj/final ({tag})",
                         **{c: cats[c].sum() / final_cats[c].sum() for c in COUNT_CATS},
                         "avg": cats["avg"].mean() / final_cats["avg"].mean()})
        q = full["quantiles"]
        inside = sum(q[t]["10"] <= fp[t] <= q[t]["90"] for t in fp.index)
        summary[tag] = {"inside 80%": f"{inside}/12", "unmatched": o["unmatched"]}
        if fix:
            teams_out = pd.DataFrame({"final": fp, "proj_det": det, "mc_mean": mc, "p_first": pf,
                                      "p10": {t: q[t]["10"] for t in fp.index},
                                      "p90": {t: q[t]["90"] for t in fp.index}})
    # Naive preseason baselines: everyone equal; last year's final standings.
    rows.append({"method": "everyone 65 points", "MAE": (65 - fp).abs().mean()})
    prev = json.loads((ra.ME_DIR / "data/league_history/standings_2025.json").read_text())
    prev_pts = pd.Series({r["team"]: float(r["total_pts"]) for r in prev["standings"]})
    common = prev_pts.index.intersection(fp.index)
    if len(common) >= 10:
        rows.append({"method": f"2025 final standings ({len(common)} teams)",
                     "MAE": (prev_pts[common] - fp[common]).abs().mean(),
                     "rho": spearman(prev_pts[common], fp[common]),
                     "champ proj rank": int(prev_pts[common].rank(ascending=False, method="min")[CHAMP])})
    teams_out["err"] = teams_out.proj_det - teams_out.final
    teams_out = teams_out.sort_values("final", ascending=False).reset_index().rename(columns={"index": "team"})
    recon = pd.DataFrame(rep).T.reset_index().rename(columns={"index": "team"})
    recon = recon[["team", "html_n", "recon_n", "overlap"]]
    return pd.DataFrame(rows), teams_out, pd.DataFrame(cat_rows), recon, summary


def run() -> dict:
    final_pts, final_cats = load_final()
    cov, det, ros, per_team, outs = asof_runs(final_pts, final_cats)
    abm_df, abm_raw = abm_compare(final_pts, outs["jul04"])
    pre_rows, pre_teams, pre_cats, recon, pre_sum = preseason(final_pts, final_cats)

    for name, df in (("q4_coverage", cov), ("q4_rerun_point_accuracy", det),
                     ("q3_ros_realization", ros), ("q4_per_team_jul", per_team),
                     ("q5_abm_vs_static", abm_df), ("q7_preseason_scores", pre_rows),
                     ("q7_preseason_teams", pre_teams), ("q7_preseason_categories", pre_cats),
                     ("q7_draft_roster_reconstruction", recon)):
        df.to_csv(TABLE_DIR / f"{name}.csv", index=False)
    (TABLE_DIR / "q7_preseason_summary.json").write_text(json.dumps(pre_sum, indent=1))

    md = ["### Q4 re-run point accuracy (current code, as-of data)\n", md_table(det),
          "\n### Q4 interval coverage and title Brier\n", md_table(cov),
          "\n### Q4 per-team (July runs)\n", md_table(per_team),
          "\n### Q3 rest-of-season realization (from Jul 1 / Jul 4 banked totals)\n",
          md_table(ros, "{:.3f}"),
          "\n### Q5 ABM vs static (as of Jul 4)\n", md_table(abm_df),
          "\n### Q7 preseason scores\n", md_table(pre_rows),
          "\n### Q7 preseason per team (AB fixed)\n", md_table(pre_teams),
          "\n### Q7 preseason categories\n", md_table(pre_cats, "{:.3f}"),
          "\n### Q7 draft roster reconstruction check\n", md_table(recon),
          f"\nPreseason summary: {json.dumps(pre_sum)}\n"]
    (TABLE_DIR / "q4_q5_q7_tables.md").write_text("\n".join(md))
    return {"cov": cov, "det": det, "ros": ros, "per_team": per_team, "abm": abm_df,
            "pre_rows": pre_rows, "pre_teams": pre_teams, "pre_cats": pre_cats,
            "recon": recon, "pre_sum": pre_sum}


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)
    r = run()
    for k, v in r.items():
        print("==", k)
        print(v.round(3).to_string() if isinstance(v, pd.DataFrame) else v)
