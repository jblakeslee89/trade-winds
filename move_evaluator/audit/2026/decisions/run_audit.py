"""
run_audit.py: single entry point that regenerates every table behind
FINDINGS.md for the 2026 in-season decision-tools audit.

    cd move_evaluator/audit/2026/decisions
    /opt/anaconda3/bin/python3 run_audit.py            # uses cached game logs
    /opt/anaconda3/bin/python3 run_audit.py --refresh  # re-download game logs

Writes CSVs to tables/ and a combined tables.md. Network: MLB Stats API
game logs (cached under cache/gamelogs/). No project file is modified.
"""
from __future__ import annotations

import shutil
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import data_layer as dl  # noqa: E402
import analyses as an  # noqa: E402

OUT = HERE / "tables"


def md(df: pd.DataFrame, floatfmt=2) -> str:
    if df is None or df.empty:
        return "(empty)\n"
    d = df.copy()
    for c in d.columns:
        if d[c].dtype.kind == "f":
            d[c] = d[c].round(floatfmt)
    cols = list(d.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for r in d.itertuples(index=False):
        lines.append("| " + " | ".join("" if (isinstance(v, float) and np.isnan(v)) else str(v) for v in r) + " |")
    return "\n".join(lines) + "\n"


def main():
    if "--refresh" in sys.argv:
        shutil.rmtree(dl.GL_DIR, ignore_errors=True)
        dl.GL_DIR.mkdir()
    OUT.mkdir(exist_ok=True)
    ctx = an.Ctx()
    sections = []

    # ---------------- Q1 / Q2 -------------------------------------------
    scored = an.score_moves(ctx)
    scored.to_csv(OUT / "all_adds_scored.csv", index=False)
    trades = an.score_trades(ctx)
    trades.to_csv(OUT / "trades_scored.csv", index=False)
    tw = scored[scored.team == dl.MY_TEAM].copy()
    cols = ["date", "kind", "player_in", "bid", "player_out", "il_player", "in_found_default",
            "est_default_delta", "est_ros_delta", "realized_delta", "realized_pts_delta", "tenure_delta",
            "miss_cause_in"]
    tw[cols].to_csv(OUT / "q1_tw_ledger_adds.csv", index=False)
    drops = an.score_drops(ctx, dl.MY_TEAM)
    drops.to_csv(OUT / "q1_tw_standalone_drops.csv", index=False)
    twt = trades[trades.team == dl.MY_TEAM]
    twt.to_csv(OUT / "q1_tw_trades.csv", index=False)

    sw = tw[tw.kind == "swap"]
    q1_sign = an.sign_accuracy(sw, ["est_default_delta", "est_ros_delta", "ytd_delta"])
    q1_sign.insert(0, "sample", "TW add/drop swaps")
    q1_sum = pd.DataFrame([dict(
        tw_adds=len(tw), swaps=len(sw), il_covers=int((tw.kind == "il_cover").sum()),
        add_only=int((tw.kind == "add_only").sum()), standalone_drops=len(drops), trades=len(twt),
        units_spent=int(tw.bid.sum()),
        in_player_missing_from_default_projections=int((~tw.in_found_default).sum()),
        sum_realized_delta_swaps=round(sw.realized_delta.sum(), 1),
        sum_tenure_delta_all_adds=round(tw.tenure_delta.sum(), 1),
        sum_realized_trade_delta=round(twt.realized_delta.sum(), 1),
    )])
    worst = sw.assign(err=(sw.est_ros_delta - sw.realized_delta)).sort_values("err", ascending=False)
    worst_cols = ["date", "player_in", "player_out", "est_ros_delta", "realized_delta", "miss_cause_in", "err"]
    sections.append(("Q1 summary", md(q1_sum)))
    sections.append(("Q1 sign accuracy (TW swaps, realized |delta| >= 0.25 SGP)", md(q1_sign)))
    sections.append(("Q1 TW ledger (adds)", md(tw[cols])))
    sections.append(("Q1 TW stand-alone drops", md(drops)))
    sections.append(("Q1 TW trades", md(twt.drop(columns=["team"]))))
    sections.append(("Q1 largest over-estimates (tool liked it more than reality)", md(worst[worst_cols].head(8))))
    sections.append(("Q1 largest under-estimates", md(worst[worst_cols].tail(8).iloc[::-1])))
    cause = sw.assign(err=(sw.est_ros_delta - sw.realized_delta).abs())
    cause_tab = cause.groupby("miss_cause_in").agg(n=("err", "size"), mean_abs_err=("err", "mean")).reset_index()
    sections.append(("Q1 miss causes (in-player, TW swaps)", md(cause_tab)))

    # Q2 league
    lg = scored.copy()
    preds = ["est_default_in", "est_ros_in", "ytd_pace_in"]
    q2a = an.corr_table(lg, "realized_in", preds, "all adds, added player")
    q2b = an.corr_table(lg[lg.in_found_default], "realized_in", preds, "adds found in default projections")
    early = lg[lg.date < dl.date(2026, 6, 1)]
    late = lg[lg.date >= dl.date(2026, 6, 1)]
    q2c = an.corr_table(early, "realized_in", preds, "adds before Jun 1")
    q2d = an.corr_table(late, "realized_in", preds, "adds Jun 1 or later")
    lsw = lg[lg.kind == "swap"]
    q2e = an.corr_table(lsw, "realized_delta", ["est_default_delta", "est_ros_delta", "ytd_delta"], "swaps, in minus out")
    q2 = pd.concat([q2a, q2b, q2c, q2d, q2e], ignore_index=True)
    q2.to_csv(OUT / "q2_correlations.csv", index=False)
    q2s = an.sign_accuracy(lsw, ["est_default_delta", "est_ros_delta", "ytd_delta"])
    q2s.insert(0, "sample", "league swaps")
    q2s.to_csv(OUT / "q2_sign_accuracy.csv", index=False)
    cov = pd.DataFrame([dict(
        adds=len(lg), found_in_default_projection=round(lg.in_found_default.mean(), 3),
        found_in_ros_projection=round(lg.in_found_ros.mean(), 3),
        added_players_with_no_mlb_stats_after_add=int((lg.realized_in.fillna(0) == 0).sum()),
        mean_realized_sgp_added=round(lg.realized_in.mean(), 2),
        mean_realized_sgp_when_missing_from_default=round(lg[~lg.in_found_default].realized_in.mean(), 2),
    )])
    by_bid = lg.assign(bid_bucket=pd.cut(lg.bid.astype(float), [-1, 0, 2, 5, 10, 100], labels=["0", "1-2", "3-5", "6-10", "11+"])) \
        .groupby("bid_bucket", observed=True).agg(n=("realized_in", "size"), mean_realized_sgp=("realized_in", "mean"),
                                                  mean_tool_ros_est=("est_ros_in", "mean")).reset_index()
    # Manager vs tool: every swap is a manager's bet that in > out.
    def mgr_tool(df, label):
        d = df[df.realized_delta.abs() >= 0.25]
        tool_yes = d.est_ros_delta > 0
        return dict(sample=label, swaps_scored=len(d),
                    manager_right=round((d.realized_delta > 0).mean(), 3),
                    tool_agreed_with_manager=round(tool_yes.mean(), 3),
                    manager_right_when_tool_agreed=round((d[tool_yes].realized_delta > 0).mean(), 3),
                    manager_right_when_tool_disagreed=round((d[~tool_yes].realized_delta > 0).mean(), 3),
                    n_tool_disagreed=int((~tool_yes).sum()))
    mt = pd.DataFrame([mgr_tool(sw, "Trade Winds swaps"), mgr_tool(lsw, "all teams swaps"),
                       mgr_tool(lsw[lsw.team != dl.MY_TEAM], "other 11 teams swaps")])
    mt.to_csv(OUT / "q1q2_manager_vs_tool.csv", index=False)
    sides = pd.concat([
        an.corr_table(lsw, "realized_in", ["est_ros_in", "ytd_pace_in"], "swaps: added player"),
        an.corr_table(lsw, "realized_out", ["est_ros_out", "ytd_pace_out"], "swaps: dropped player"),
    ], ignore_index=True)
    sides.to_csv(OUT / "q2_in_vs_out_skill.csv", index=False)
    oc = lsw.groupby("miss_cause_out").agg(n=("realized_out", "size"),
                                           mean_est_ros_out=("est_ros_out", "mean"),
                                           mean_realized_out=("realized_out", "mean")).reset_index()
    sections.append(("Q1/Q2 manager vs tool on add/drop swaps", md(mt, 3)))
    sections.append(("Q2 where the swap skill is lost: added vs dropped player", md(sides, 3)))
    sections.append(("Q2 dropped players by miss cause", md(oc)))
    sections.append(("Q2 coverage", md(cov)))
    sections.append(("Q2 correlation with realized ROS SGP", md(q2, 3)))
    sections.append(("Q2 sign accuracy, league swaps", md(q2s, 3)))
    sections.append(("Q2 realized value by winning bid", md(by_bid)))

    # ---------------- Q3 -------------------------------------------------
    mvr, mvr_sum = an.marginal_vs_raw(scored, trades)
    mvr.to_csv(OUT / "q3_marginal_vs_raw.csv", index=False)
    mvr_sum.to_csv(OUT / "q3_summary.csv", index=False)
    xt = pd.crosstab(mvr.raw_band, mvr.marg_band).reset_index().rename(columns={"raw_band": "raw \\ marginal"})
    dis = mvr[mvr.disagree].sort_values("date")
    sections.append(("Q3 summary (moves Jun 3 onward, all teams)", md(mvr_sum, 3)))
    sections.append(("Q3 raw-SGP band vs marginal-points band", md(xt)))
    sections.append(("Q3 disagreements", md(dis[["date", "team", "kind", "player_in", "player_out", "est_ros_delta",
                                                 "proj_marginal_pts", "realized_pts_delta", "raw_right", "marg_right"]])))

    # ---------------- Q4 -------------------------------------------------
    sv = an.saves_analysis(ctx)
    pd.DataFrame([sv["mlb"]]).to_csv(OUT / "q4_mlb_saves.csv", index=False)
    sv["team_saves"].to_csv(OUT / "q4_team_save_sources.csv", index=False)
    sv["team_save_detail"].to_csv(OUT / "q4_team_save_detail.csv", index=False)
    sv["depth_chart"].to_csv(OUT / "q4_depth_chart_accuracy.csv", index=False)
    dc = sv["depth_chart"]
    dsum = pd.DataFrame([dict(
        teams=len(dc), listed_closer_led_team_in_saves=int(dc.listed_closer_led.sum()),
        top_saver_was_listed_in_top3=int(dc.top_saver_listed.sum()),
        mean_listed_closer_share=round(dc.closer_share.mean(), 3),
        first_in_line_with_5plus_sv=int((dc.first_sv_after >= 5).sum()),
        mean_first_in_line_sv=round(dc.first_sv_after.mean(), 1),
        mean_second_in_line_sv=round(dc.second_sv_after.mean(), 1),
        mean_listed_closer_sv=round(dc.closer_sv_after.mean(), 1),
    )])
    sections.append(("Q4 MLB-wide saves", md(pd.DataFrame([sv["mlb"]]), 3)))
    sections.append(("Q4 opening-day roster rebuild check vs CBS draft HTML", md(sv["draft_check"])))
    sections.append(("Q4 fantasy team save sources", md(sv["team_saves"], 3)))
    sections.append(("Q4 depth chart (Jul 3 snapshot) vs saves Jul 4 onward: summary", md(dsum, 3)))
    sections.append(("Q4 depth chart detail", md(dc, 3)))

    il = an.il_panel_oos()
    il["summary"].to_csv(OUT / "il_panel_oos_2026.csv", index=False)
    il["calibration"].to_csv(OUT / "il_panel_calibration_2026.csv", index=False)
    sections.append(("IL panel model, out of sample on 2026", md(il["summary"], 4)))
    sections.append(("IL panel calibration by predicted quintile, 2026", md(il["calibration"], 3)))

    with open(HERE / "tables.md", "w") as f:
        f.write("# 2026 decision-tools audit: generated tables\n\nRegenerate with `run_audit.py`. "
                "Values are rest-of-season SGP unless labeled pts (roto points).\n\n")
        for title, body in sections:
            f.write(f"## {title}\n\n{body}\n")
    print("wrote", OUT, "and tables.md")


if __name__ == "__main__":
    main()
