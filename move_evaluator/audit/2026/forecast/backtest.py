"""Questions 1-3: accuracy over time, naive baselines, bias."""
from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd

from common import (CATS, COUNT_CATS, TABLE_DIR, corrupt_teams, elapsed_fraction,
                    git_show, load_final, load_snapshots, md_table,
                    parse_standings_doc, roto_points, spearman)

CHAMP = "Trade Winds"
STANDINGS_PATH = "move_evaluator/data/league_history/standings_2026.json"
# In-season commits that carry a standings file (git log on the path).
ASOF_COMMITS = [("5221d20", date(2026, 7, 1)), ("d92fbd9", date(2026, 7, 1)),
                ("e1786a1", date(2026, 7, 4))]


def per_snapshot(snaps, final_pts, final_cats):
    fp = pd.Series(final_pts)
    spread = final_cats.max() - final_cats.min()
    rows, cat_rows = [], []
    for s in snaps:
        pp = pd.Series(s["_proj_pts"])
        lp = pd.Series(s["_live_pts"])
        bad = corrupt_teams(s["_proj_cats"])
        pc = s["_proj_cats"].loc[final_cats.index]
        err = pc - final_cats
        mae = (pp - fp).abs().mean()
        mae_carry = (lp - fp).abs().mean()
        shrink = 0.5 * lp + 0.5 * lp.mean()
        blend = 0.5 * pp + 0.5 * lp
        leader_fc = pp.idxmax()
        leader_live = lp.idxmax()
        rows.append({
            "date": s["_date"].isoformat(), "file": s["_file"].replace("forecast_2026_", "").replace(".json", ""),
            "primary": s["_primary"], "regime": s.get("blend_source"),
            "elapsed": round(elapsed_fraction(s["_date"]), 2),
            "corrupt": ",".join(bad) or "",
            "mae_fc": mae, "mae_carry": mae_carry,
            "rmse_fc": float(np.sqrt(((pp - fp) ** 2).mean())),
            "rmse_carry": float(np.sqrt(((lp - fp) ** 2).mean())),
            "mae_pts_shrink": (shrink - fp).abs().mean(),
            "mae_blend50": (blend - fp).abs().mean(),
            "skill_vs_carry": 1 - mae / mae_carry,
            "rho_fc": spearman(pp, fp), "rho_carry": spearman(lp, fp),
            "max_abs_err_fc": (pp - fp).abs().max(),
            "fc_leader": leader_fc, "live_leader": leader_live,
            "champ_proj_rank": int(pp.rank(ascending=False, method="min")[CHAMP]),
            "champ_first_fc": leader_fc == CHAMP and (pp == pp.max()).sum() == 1,
            "champ_first_live": leader_live == CHAMP and (lp == lp.max()).sum() == 1,
        })
        cr = {"date": s["_date"].isoformat(), "file": rows[-1]["file"], "primary": s["_primary"],
              "corrupt": bool(bad)}
        ok = [t for t in final_cats.index if t not in bad]
        for c in CATS:
            cr[f"{c}_mae%"] = 100 * (err.loc[ok, c].abs().mean() / spread[c])
            cr[f"{c}_bias%"] = 100 * (err.loc[ok, c].mean() / spread[c])
        for c in COUNT_CATS:
            cr[f"{c}_lgratio"] = pc.loc[ok, c].sum() / final_cats.loc[ok, c].sum()
        cat_rows.append(cr)
    return pd.DataFrame(rows), pd.DataFrame(cat_rows)


def pace_baselines(final_pts, final_cats, snaps):
    """Category-total and points baselines from the only in-season standings
    files that carry category totals (Jul 1 and Jul 4)."""
    fp = pd.Series(final_pts)
    spread = final_cats.max() - final_cats.min()
    out = []
    for commit, d in ASOF_COMMITS:
        doc = json.loads(git_show(commit, STANDINGS_PATH))
        pts, cats = parse_standings_doc(doc)
        if cats is None:
            out.append({"commit": commit, "asof": d.isoformat(), "note": "no category totals (early schema)"})
            continue
        cur = pd.DataFrame(cats).T[CATS].loc[final_cats.index]
        f = elapsed_fraction(d)
        pace = cur.copy()
        for c in COUNT_CATS:
            pace[c] = cur[c] / f
        shrink = 0.5 * pace + 0.5 * pace.mean()
        # nearest snapshot taken on/after the standings date
        cand = [s for s in snaps if s["_date"] >= d and s["_primary"]]
        snap = min(cand, key=lambda s: s["_date"])
        fc = snap["_proj_cats"].loc[final_cats.index]
        for name, frame in (("pace", pace), ("pace_shrink50", shrink),
                            (f"forecast {snap['_date']}", fc)):
            e = (frame - final_cats)
            row = {"commit": commit, "asof": d.isoformat(), "method": name,
                   "elapsed": round(f, 3)}
            for c in CATS:
                row[c] = 100 * e[c].abs().mean() / spread[c]
            row["mean_cat_mae%"] = np.mean([row[c] for c in CATS])
            rp = roto_points(frame)
            row["pts_mae"] = (rp - fp).abs().mean()
            row["pts_rho"] = spearman(rp, fp)
            out.append(row)
        # carry-forward points as of that date (CBS points)
        lp = pd.Series(pts)
        out.append({"commit": commit, "asof": d.isoformat(), "method": "carry-forward points",
                    "elapsed": round(f, 3), "pts_mae": (lp - fp).abs().mean(),
                    "pts_rho": spearman(lp, fp)})
    return pd.DataFrame(out)


def team_bias(snaps, final_pts):
    fp = pd.Series(final_pts)
    recs = []
    for s in snaps:
        if not s["_primary"] or corrupt_teams(s["_proj_cats"]):
            continue
        pp = pd.Series(s["_proj_pts"])
        lp = pd.Series(s["_live_pts"])
        for t in fp.index:
            recs.append({"team": t, "regime": s.get("blend_source"),
                         "fc_err": pp[t] - fp[t], "carry_err": lp[t] - fp[t]})
    df = pd.DataFrame(recs)
    g = df.groupby("team").agg(final=("team", lambda x: fp[x.iloc[0]]),
                               mean_fc_err=("fc_err", "mean"),
                               mean_abs_fc_err=("fc_err", lambda x: x.abs().mean()),
                               mean_carry_err=("carry_err", "mean"))
    late = df[df.regime == "steamer_ros"].groupby("team")["fc_err"].mean().rename("mean_fc_err_jul+")
    early = df[df.regime != "steamer_ros"].groupby("team")["fc_err"].mean().rename("mean_fc_err_jun")
    g = g.join(early).join(late).sort_values("final", ascending=False)
    return g.reset_index()


def run() -> dict:
    final_pts, final_cats = load_final()
    snaps = load_snapshots()
    acc, cat = per_snapshot(snaps, final_pts, final_cats)
    pace = pace_baselines(final_pts, final_cats, snaps)
    tb = team_bias(snaps, final_pts)

    acc.to_csv(TABLE_DIR / "q1_accuracy_by_snapshot.csv", index=False)
    cat.to_csv(TABLE_DIR / "q1_category_errors_by_snapshot.csv", index=False)
    pace.to_csv(TABLE_DIR / "q2_pace_baselines.csv", index=False)
    tb.to_csv(TABLE_DIR / "q3_team_bias.csv", index=False)

    good = acc[acc.primary & (acc.corrupt == "")]
    summ = []
    for label, sub in (("June (actual+ros, pre-rebase)", good[good.regime != "steamer_ros"]),
                       ("Jul 4 to Aug 3 (rebase)", good[(good.regime == "steamer_ros") & (good.date <= "2026-08-03")]),
                       ("Aug 10 to Sep 21 (rebase)", good[good.date >= "2026-08-10"]),
                       ("All usable", good)):
        summ.append({"window": label, "n": len(sub), "mae_fc": sub.mae_fc.mean(),
                     "mae_carry": sub.mae_carry.mean(), "mae_pts_shrink": sub.mae_pts_shrink.mean(),
                     "mae_blend50": sub.mae_blend50.mean(),
                     "rho_fc": sub.rho_fc.mean(), "rho_carry": sub.rho_carry.mean(),
                     "champ_first_fc": int(sub.champ_first_fc.sum()),
                     "champ_first_live": int(sub.champ_first_live.sum())})
    summ = pd.DataFrame(summ)

    # Empirical error band: RMSE of the forecast against remaining season
    # fraction, fitted as RMSE = a * remaining**b on usable snapshots.
    rem = 1 - good.elapsed.astype(float)
    b, loga = np.polyfit(np.log(rem), np.log(good.rmse_fc), 1)
    band = pd.DataFrame({"remaining": [0.5, 0.4, 0.3, 0.2, 0.1, 0.05]})
    band["fitted RMSE (pts)"] = np.exp(loga) * band.remaining ** b
    band["80% half-width (1.28 x RMSE)"] = 1.28 * band["fitted RMSE (pts)"]
    band.attrs["fit"] = f"RMSE = {np.exp(loga):.1f} x remaining^{b:.2f}"
    band.to_csv(TABLE_DIR / "q4_empirical_error_band.csv", index=False)
    summ.to_csv(TABLE_DIR / "q2_window_summary.csv", index=False)

    catg = cat[cat.primary]
    cat_summary = pd.DataFrame({
        c: {"mae% (all usable)": catg[f"{c}_mae%"].mean(),
            "mae% Jun": catg[catg.date < "2026-07-01"][f"{c}_mae%"].mean(),
            "mae% Jul-Aug3": catg[(catg.date >= "2026-07-01") & (catg.date <= "2026-08-03")][f"{c}_mae%"].mean(),
            "mae% Aug10+": catg[catg.date >= "2026-08-10"][f"{c}_mae%"].mean(),
            "bias% Jun": catg[catg.date < "2026-07-01"][f"{c}_bias%"].mean(),
            "bias% Jul+": catg[catg.date >= "2026-07-01"][f"{c}_bias%"].mean(),
            "league ratio Jun": catg[catg.date < "2026-07-01"].get(f"{c}_lgratio", pd.Series(dtype=float)).mean(),
            "league ratio Jul+": catg[catg.date >= "2026-07-01"].get(f"{c}_lgratio", pd.Series(dtype=float)).mean()}
        for c in CATS}).T
    cat_summary.index.name = "cat"
    cat_summary = cat_summary.reset_index()
    cat_summary.to_csv(TABLE_DIR / "q1_category_summary.csv", index=False)

    md = []
    md.append("### Q1 accuracy by snapshot\n")
    show = acc[["date", "file", "primary", "regime", "elapsed", "corrupt", "mae_fc", "mae_carry",
                "skill_vs_carry", "rho_fc", "rho_carry", "fc_leader", "champ_proj_rank", "live_leader"]]
    md.append(md_table(show))
    md.append("\n### Q1 category error (MAE as % of final league spread; bias = mean signed error)\n")
    md.append(md_table(cat_summary, "{:.3f}"))
    md.append("\n### Q2 window summary (primary, non-corrupt snapshots)\n")
    md.append(md_table(summ))
    md.append(f"\n### Q4 empirical error band ({band.attrs['fit']})\n")
    md.append(md_table(band))
    md.append("\n### Q2 pace baselines (only Jul 1 / Jul 4 have category totals)\n")
    md.append(md_table(pace.fillna(np.nan)))
    md.append("\n### Q3 per-team bias (proj minus final points)\n")
    md.append(md_table(tb))
    (TABLE_DIR / "q1_q3_tables.md").write_text("\n".join(md))
    return {"acc": acc, "cat": cat, "pace": pace, "team_bias": tb, "summary": summ, "band": band,
            "cat_summary": cat_summary}


if __name__ == "__main__":
    r = run()
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 40)
    print(r["acc"].drop(columns=["file"]).round(3).to_string())
    print(r["summary"].round(3).to_string())
    print(r["cat_summary"].round(3).to_string())
    print(r["pace"].round(2).to_string())
    print(r["team_bias"].round(2).to_string())
