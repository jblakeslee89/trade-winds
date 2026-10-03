"""Backtest candidate add/drop verdict rules on 2026 league swaps.

Uses the decisions audit's scored adds (tables/all_adds_scored.csv) plus
facts knowable on the move date: the dropped player's MLB status (IL,
optioned/DFA) from data/il_history/il_2026.csv, and his last-14-day usage
and saves from cached MLB game logs. Prints sign accuracy and Spearman of
each rule against realized rest-of-season SGP (in minus out).

Run: /opt/anaconda3/bin/python3 audit/2026/decisions/swap_rule/backtest.py
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import data_layer as dl  # noqa: E402

ME = HERE.parents[3]
sc = pd.read_csv(HERE.parent / "tables" / "all_adds_scored.csv", parse_dates=["date"])
sw = sc[sc.player_out.notna() & sc.realized_delta.notna() & sc.est_ros_delta.notna()].copy()
sw["d"] = sw["date"].dt.date

ids = dl.build_id_map()
il = pd.read_csv(ME / "data" / "il_history" / "il_2026.csv", parse_dates=["date"])
il["d"] = il["date"].dt.date
desc = il["description"].str.lower().fillna("")
il["ev"] = np.select(
    [desc.str.contains("placed") & desc.str.contains("injured"),
     desc.str.contains("activated") | desc.str.contains("reinstated"),
     il["type"].isin(["Optioned", "Designated for Assignment", "Released", "Outrighted"]),
     il["type"].isin(["Recalled", "Selected"])],
    ["il", "back", "down", "back"], default="")
il = il[il.ev != ""]
by_pid = {int(k): g.sort_values("d") for k, g in il.dropna(subset=["player_id"]).groupby("player_id")}


def status(pid, d):
    g = by_pid.get(pid)
    if g is None:
        return ""
    g = g[g.d < d]
    return "" if g.empty else (g.iloc[-1].ev if g.iloc[-1].ev in ("il", "down") else "")


def recent(pid, side, d, days=14):
    grp = "hitting" if side == "batting" else "pitching"
    gl = dl.fetch_gamelog(pid, grp)
    if gl is None or gl.empty:
        return 0.0, 0.0, 0.0
    w = gl[(gl.date >= d - timedelta(days=days)) & (gl.date < d)]
    prior = gl[(gl.date >= d - timedelta(days=45)) & (gl.date < d - timedelta(days=days))]
    if side == "batting":
        return float(w.pa.sum()), 0.0, 0.0
    return float(w.outs.sum() / 3), float(w.sv.sum()), float(prior.sv.sum())


rows = []
for r in sw.itertuples():
    k_out = dl.ckey(r.player_out)
    pid_out = ids.get(k_out)
    pid_in = int(r.in_mlb_id) if pd.notna(r.in_mlb_id) else ids.get(dl.ckey(r.player_in))
    side_out = r.out_side if isinstance(r.out_side, str) else r.side
    st = status(pid_out, r.d) if pid_out else ""
    use_o, sv14_o, svp_o = recent(pid_out, side_out, r.d) if pid_out else (0, 0, 0)
    use_i, sv14_i, svp_i = recent(pid_in, r.side, r.d) if pid_in else (0, 0, 0)
    rows.append(dict(status_out=st, use14_out=use_o, sv14_out=sv14_o, svprior_out=svp_o,
                     use14_in=use_i, sv14_in=sv14_i, svprior_in=svp_i))
f = pd.concat([sw.reset_index(drop=True), pd.DataFrame(rows)], axis=1)
f["elapsed"] = f["d"].apply(dl.season_frac_elapsed)
f.to_csv(HERE / "swap_features.csv", index=False)

# Inactive dropped player: on IL, optioned/DFA, or a hitter with under 10 PA
# (pitcher under 2 IP) in the last 14 days.
lo_use = np.where(f.out_side.fillna(f.side) == "batting", f.use14_out < 10, f.use14_out < 2)
f["inactive_out"] = (f.status_out != "") | lo_use
f["lost_close_out"] = (f.svprior_out >= 2) & (f.sv14_out == 0)
f["closing_in"] = f.sv14_in >= 1


def score(name, est):
    m = f.realized_delta.abs() >= 0.25
    acc = (np.sign(est[m]) == np.sign(f.realized_delta[m])).mean()
    rho = spearmanr(est, f.realized_delta).statistic
    print(f"{name:52s} n={m.sum():3d}  sign={acc:.3f}  rho={rho:+.3f}")
    return acc


print(f"swaps: {len(f)}  inactive_out: {f.inactive_out.mean():.2f}  "
      f"lost_close_out: {f.lost_close_out.sum()}  closing_in: {f.closing_in.sum()}")
score("ROS projection (current tool, ROS mode)", f.est_ros_delta)
score("YTD pace", f.ytd_delta)
best = None
for disc in (0.0, 0.25, 0.5, 0.75):
    out = f.est_ros_out * np.where(f.inactive_out, disc, 1.0)
    out = out * np.where(f.lost_close_out, 0.6, 1.0)
    for w in (0.0, 0.25, 0.5):
        wt = w * f.elapsed
        est_in = (1 - wt) * f.est_ros_in + wt * f.ytd_pace_in
        est_out = (1 - wt) * out + wt * f.ytd_pace_out
        a = score(f"inactive x{disc}, lost-closer x0.6, ytd w={w}*elapsed", est_in - est_out)
        if best is None or a > best[0]:
            best = (a, disc, w)
print("best:", best)
