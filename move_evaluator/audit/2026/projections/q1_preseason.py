"""
Q1: preseason accuracy by system, plus talent vs playing-time decomposition.

Population: the draft-day "relevant" set (top 300 hitters / 250 pitchers by
the tool's own draft-day total SGP, 22 eligible MLB teams). Every system
covers all of them (one pitcher lacks ZiPS). Actuals: Fangraphs final, filled
from the MLB Stats API below 50 PA / 10 IP, zero if the player never appeared
(6 hitters, 11 pitchers in the relevant set).

Naive baselines:
  - naive_pt: every hitter 550 PA / every pitcher his role mean (SP 160 IP,
    RP 60 IP) at the tool's rates (tests the value of PT projections)
  - flat: every player gets the relevant-set mean line (tests skill ranking)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import base
import common as c

SYSTEMS = ["atc", "steamer", "zips", "depthcharts", "tool"]
BAT_COUNT = ["pa", "hr", "r", "rbi", "sb"]
PIT_COUNT = ["ip", "w", "k", "sv"]


def _add_derived(p: pd.DataFrame, side: str, pref: str) -> None:
    if side == "batting":
        p[f"{pref}_sgp"] = c.bat_sgp(pd.DataFrame({k: p[f"{pref}_{k}"] for k in ["hr", "r", "rbi", "sb", "ab", "h"]}))
    else:
        era = p[f"{pref}_era"]
        whip = p[f"{pref}_whip"]
        p[f"{pref}_sgp"] = c.pit_sgp(pd.DataFrame({"w": p[f"{pref}_w"], "k": p[f"{pref}_k"],
                                                   "sv": p[f"{pref}_sv"], "era": era,
                                                   "whip": whip, "ip": p[f"{pref}_ip"]}))


def prep(side: str) -> pd.DataFrame:
    p = base.build(side)
    p = p[p["relevant"]].copy()
    if side == "batting":
        # The tool's PA adjustment scales H to Depth Charts PA but leaves AB
        # unscaled (see FINDINGS), so tool H/AB is not its AVG. Use the tool's
        # AVG column and an AB consistent with its PA.
        abpa = np.nanmean([p[f"{s}_ab"] / p[f"{s}_pa"] for s in ("atc", "steamer", "zips")], axis=0)
        p["tool_ab"] = p["tool_pa"] * abpa
        for s in SYSTEMS:
            p[f"{s}_h"] = p[f"{s}_avg"] * p[f"{s}_ab"]
        p["act_h"] = p["act_h"].fillna(0)
        p["act_avg"] = np.where(p["act_ab"] > 0, p["act_h"] / p["act_ab"], np.nan)
    else:
        p["act_era"] = np.where(p["act_ip"] > 0, p["act_er"] * 9 / p["act_ip"], np.nan)
        p["act_whip"] = np.where(p["act_ip"] > 0, (p["act_h"] + p["act_bb"]) / p["act_ip"], np.nan)
    for s in SYSTEMS + ["act"]:
        _add_derived(p, side, s)
    return p


def accuracy_table(p: pd.DataFrame, side: str) -> pd.DataFrame:
    rows = []
    count = BAT_COUNT if side == "batting" else PIT_COUNT
    vol = "pa" if side == "batting" else "ip"
    rates = ["avg"] if side == "batting" else ["era", "whip"]
    wcol = "act_ab" if side == "batting" else "act_ip"
    # flat baseline
    for s in SYSTEMS + ["flat"]:
        for st in count + rates + ["sgp"]:
            if s == "flat":
                pred = pd.Series(p[f"tool_{st}"].mean(), index=p.index)
            else:
                pred = p[f"{s}_{st}"]
            a = p[f"act_{st}"]
            if st in rates:
                w = p[wcol]
                m = w > 0
                rmse = c.rmse(pred[m], a[m], w[m])
                b = c.bias(pred[m], a[m], w[m])
                mae = np.nan
                big = p[wcol] >= (300 if side == "batting" else 80)
                rho = c.spearman(pred[big], a[big]) if s != "flat" else np.nan
            else:
                rmse, mae, b = c.rmse(pred, a), c.mae(pred, a), c.bias(pred, a)
                rho = c.spearman(pred, a) if s != "flat" else np.nan
            rows.append({"system": s, "stat": st, "rmse": rmse, "mae": mae,
                         "bias": b, "spearman": rho})
    return pd.DataFrame(rows)


def decomposition(p: pd.DataFrame, side: str) -> pd.DataFrame:
    """
    For counting stats, split error into talent and playing time:
      talent-only RMSE = RMSE(proj_rate x actual_vol, actual)
      PT-only RMSE     = RMSE(actual_rate x proj_vol, actual)
    restricted to players with real volume (>=100 PA / >=20 IP) so actual
    rates are defined. Rate RMSE is volume-weighted by actual volume.
    """
    vol = "pa" if side == "batting" else "ip"
    count = ["hr", "r", "rbi", "sb"] if side == "batting" else ["w", "k", "sv"]
    q = p[p[f"act_{vol}"] >= (100 if side == "batting" else 20)]
    rows = []
    for s in SYSTEMS:
        for st in count:
            prate = q[f"{s}_{st}"] / q[f"{s}_{vol}"]
            arate = q[f"act_{st}"] / q[f"act_{vol}"]
            full = c.rmse(q[f"{s}_{st}"], q[f"act_{st}"])
            tal = c.rmse(prate * q[f"act_{vol}"], q[f"act_{st}"])
            pt = c.rmse(arate * q[f"{s}_{vol}"], q[f"act_{st}"])
            scale = 600 if side == "batting" else 150
            rows.append({"system": s, "stat": st, "n": len(q), "full_rmse": full,
                         "talent_only_rmse": tal, "pt_only_rmse": pt,
                         f"rate_rmse_per{scale}": c.rmse(prate * scale, arate * scale, q[f"act_{vol}"]),
                         "rate_spearman": c.spearman(prate, arate)})
    return pd.DataFrame(rows)


def pt_table(p: pd.DataFrame, side: str) -> pd.DataFrame:
    vol = "pa" if side == "batting" else "ip"
    rows = []
    cand = {s: p[f"{s}_{vol}"] for s in ["atc", "steamer", "zips", "depthcharts"]}
    cand["mean_atc_stm_zips"] = p[[f"{s}_{vol}" for s in ["atc", "steamer", "zips"]]].mean(axis=1)
    if side == "batting":
        cand["naive_550"] = pd.Series(550.0, index=p.index)
    else:
        sp = p["tool_gs"] >= 10
        cand["naive_role"] = pd.Series(np.where(sp, 160.0, 60.0), index=p.index)
    a = p[f"act_{vol}"]
    for k, v in cand.items():
        rows.append({"pt_source": k, "rmse": c.rmse(v, a), "mae": c.mae(v, a),
                     "bias": c.bias(v, a), "spearman": c.spearman(v, a),
                     "realized_pct_of_proj": float(a.sum() / v.sum() * 100)})
    return pd.DataFrame(rows)


def run() -> dict:
    out = {}
    for side in ("batting", "pitching"):
        p = prep(side)
        acc = accuracy_table(p, side)
        c.save(acc, f"q1_accuracy_{side}")
        wide = acc.pivot(index="system", columns="stat", values="rmse").reset_index()
        c.save(wide, f"q1_rmse_wide_{side}")
        rho = acc.pivot(index="system", columns="stat", values="spearman").reset_index()
        c.save(rho, f"q1_spearman_wide_{side}")
        dec = decomposition(p, side)
        c.save(dec, f"q1_decomp_{side}")
        pt = pt_table(p, side)
        c.save(pt, f"q1_pt_{side}")
        out[side] = (acc, dec, pt)
        print(side)
        print(wide.to_string())
        print(rho.to_string())
        print(dec.to_string())
        print(pt.to_string())
    return out


if __name__ == "__main__":
    run()
