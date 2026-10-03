"""
Q6: systematic biases in the tool's draft-day projections (relevant set).

  - category-level bias: aggregate realized / projected, split into a
    playing-time part and a talent (rate) part
  - subgroups: rookies (no 2025 MLB appearance), offseason team changers,
    players traded during 2026, age bands, draft-day value tiers
  - closer volatility: projected closers' realized saves and the share of
    league saves that came from pitchers projected for few or none
  - pitcher innings risk: realized IP / projected IP for starters
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import common as c
import q1_preseason as q1


def team_flags(side: str) -> pd.DataFrame:
    g = "hitting" if side == "batting" else "pitching"
    t25 = c.mlbapi_range(g, "2025-03-01", "2025-10-01", season=2025)[["key", "team_api"]]
    early = c.mlbapi_range(g, "2026-03-01", "2026-04-30")[["key", "team_api"]]
    full = c.mlbapi_range(g, "2026-03-01", c.SEASON_END)[["key", "team_api", "num_teams"]]
    df = full.merge(early, on="key", how="left", suffixes=("_full", "_early"))
    df["team26_start"] = df["team_api_early"].fillna(df["team_api_full"])
    df = df.merge(t25.rename(columns={"team_api": "team25"}), on="key", how="left")
    df["offseason_mover"] = df["team25"].notna() & (df["team25"] != df["team26_start"])
    df["traded_2026"] = df["num_teams"] > 1
    return df[["key", "team25", "team26_start", "offseason_mover", "traded_2026"]]


def ratios(g: pd.DataFrame, side: str) -> dict:
    vol = "pa" if side == "batting" else "ip"
    cats = ["hr", "r", "rbi", "sb"] if side == "batting" else ["w", "k", "sv"]
    out = {"n": len(g), "pt_realized_pct": 100 * g[f"act_{vol}"].sum() / g[f"tool_{vol}"].sum()}
    q = g[g[f"act_{vol}"] > 0]
    for st in cats:
        exp_at_act_vol = (q[f"tool_{st}"] / q[f"tool_{vol}"] * q[f"act_{vol}"]).sum()
        out[f"{st}_talent_pct"] = 100 * q[f"act_{st}"].sum() / exp_at_act_vol
    if side == "batting":
        out["avg_diff_pts"] = 1000 * ((q["act_h"].sum() / q["act_ab"].sum())
                                       - np.average(q["tool_avg"], weights=q["act_ab"]))
    else:
        out["era_diff"] = (q["act_er"].sum() * 9 / q["act_ip"].sum()
                           - np.average(q["tool_era"], weights=q["act_ip"]))
        out["whip_diff"] = ((q["act_h"].sum() + q["act_bb"].sum()) / q["act_ip"].sum()
                            - np.average(q["tool_whip"], weights=q["act_ip"]))
    out["value_bias_sgp"] = float((g["tool_sgp"] - g["act_sgp"]).mean())
    return out


def run():
    pl25 = set(pd.read_csv(c.ME_DIR / "data/il_history/players_2025.csv")["player_id"].astype(str))
    cat_rows, grp_rows = [], []
    res = {}
    for side in ("batting", "pitching"):
        p = q1.prep(side)
        p = p.merge(team_flags(side), on="key", how="left")
        p["rookie"] = ~p["mlbam"].isin(pl25)
        bd = pd.concat([pd.read_csv(c.ME_DIR / f"data/il_history/players_{y}.csv") for y in (2026, 2025, 2024)])
        bd = bd.drop_duplicates("player_id").set_index(bd.drop_duplicates("player_id")["player_id"].astype(str))["birth_date"]
        p["Age"] = (pd.Timestamp("2026-06-30") - pd.to_datetime(p["mlbam"].map(bd), errors="coerce")).dt.days / 365.25
        res[side] = p
        # category-level
        vol = "pa" if side == "batting" else "ip"
        cats = (["pa", "hr", "r", "rbi", "sb"] if side == "batting" else ["ip", "w", "k", "sv"])
        for st in cats:
            proj, act = p[f"tool_{st}"].sum(), p[f"act_{st}"].sum()
            r = {"side": side, "stat": st, "proj_total": proj, "act_total": act,
                 "realized_pct": 100 * act / proj}
            if st != vol:
                q = p[p[f"act_{vol}"] > 0]
                r["talent_only_pct"] = 100 * q[f"act_{st}"].sum() / (q[f"tool_{st}"] / q[f"tool_{vol}"] * q[f"act_{vol}"]).sum()
            cat_rows.append(r)
        q = p[p[f"act_{vol}"] > 0]
        if side == "batting":
            cat_rows.append({"side": side, "stat": "avg (AB-weighted, pts)",
                             "proj_total": np.average(q["tool_avg"], weights=q["act_ab"]),
                             "act_total": q["act_h"].sum() / q["act_ab"].sum()})
        else:
            cat_rows.append({"side": side, "stat": "era (IP-weighted)",
                             "proj_total": np.average(q["tool_era"], weights=q["act_ip"]),
                             "act_total": q["act_er"].sum() * 9 / q["act_ip"].sum()})
            cat_rows.append({"side": side, "stat": "whip (IP-weighted)",
                             "proj_total": np.average(q["tool_whip"], weights=q["act_ip"]),
                             "act_total": (q["act_h"].sum() + q["act_bb"].sum()) / q["act_ip"].sum()})
        # subgroups
        groups = {
            "all": p.index == p.index,
            "rookie (no 2025 MLB)": p["rookie"],
            "veteran": ~p["rookie"],
            "offseason team change": p["offseason_mover"].fillna(False).astype(bool),
            "same team": ~p["offseason_mover"].fillna(False).astype(bool) & ~p["rookie"],
            "traded during 2026": p["traded_2026"].fillna(False).astype(bool),
            "age <=25": p["Age"] <= 25,
            "age 26-30": p["Age"].between(26, 30),
            "age 31+": p["Age"] >= 31,
            "value rank 1-50": p["value_rank"] <= 50,
            "value rank 51-150": p["value_rank"].between(51, 150),
            "value rank 151+": p["value_rank"] > 150,
        }
        for name, m in groups.items():
            g = p[m.fillna(False) if hasattr(m, "fillna") else m]
            if len(g) < 8:
                continue
            grp_rows.append({"side": side, "group": name, **ratios(g, side)})
    ct = pd.DataFrame(cat_rows)
    gt = pd.DataFrame(grp_rows)
    c.save(ct, "q6_category_bias")
    c.save(gt, "q6_subgroups")

    # closers
    pp = res["pitching"]
    cl = pp[pp["tool_sv"] >= 15]
    clos = {"projected closers (tool SV>=15)": len(cl),
            "mean projected SV": cl["tool_sv"].mean(),
            "mean actual SV": cl["act_sv"].mean(),
            "median actual / projected": (cl["act_sv"] / cl["tool_sv"]).median(),
            "share with < 50% of projected SV": (cl["act_sv"] < 0.5 * cl["tool_sv"]).mean(),
            "share with >= 100% of projected SV": (cl["act_sv"] >= cl["tool_sv"]).mean(),
            "RMSE SV (closers)": c.rmse(cl["tool_sv"], cl["act_sv"]),
            "SD of actual SV (closers)": cl["act_sv"].std()}
    # league saves by projection status (all MLB pitchers, eligible teams by projection)
    allp = __import__("base").build("pitching")
    fin = c.final_actuals("pitching")[["key", "sv"]].rename(columns={"sv": "fsv"})
    allp = fin.merge(allp[["key", "tool_sv"]], on="key", how="left")
    tot = allp["fsv"].sum()
    clos["league saves from pitchers projected SV < 5 (or unprojected)"] = \
        allp.loc[(allp["tool_sv"].fillna(0) < 5), "fsv"].sum() / tot
    clos["league saves from pitchers projected SV >= 15"] = \
        allp.loc[(allp["tool_sv"].fillna(0) >= 15), "fsv"].sum() / tot
    clt = pd.DataFrame([{"measure": k, "value": v} for k, v in clos.items()])
    c.save(clt, "q6_closers")

    # pitcher innings risk vs hitter PA risk
    rows = []
    sp = pp[pp["tool_gs"] >= 15]
    rp = pp[pp["tool_gs"] < 5]
    hb = res["batting"]
    for name, g, vol in (("starters (proj GS>=15)", sp, "ip"), ("relievers (proj GS<5)", rp, "ip"),
                         ("hitters", hb, "pa"), ("hitters proj >=550 PA", hb[hb["tool_pa"] >= 550], "pa")):
        r = g[f"act_{vol}"] / g[f"tool_{vol}"]
        rows.append({"group": name, "n": len(g), "aggregate_pct": 100 * g[f"act_{vol}"].sum() / g[f"tool_{vol}"].sum(),
                     "median_pct": 100 * r.median(), "share_below_50pct": 100 * (r < 0.5).mean(),
                     "share_below_75pct": 100 * (r < 0.75).mean(), "share_above_100pct": 100 * (r >= 1).mean()})
    vt = pd.DataFrame(rows)
    c.save(vt, "q6_volume_risk")
    print(ct.to_string()); print(gt.to_string()); print(clt.to_string()); print(vt.to_string())
    return ct, gt, clt, vt


if __name__ == "__main__":
    run()


def environment_check():
    """
    Talent-only ratios for EVERY projected player with real volume (not just
    the relevant set). If the relevant-set shortfall also appears here, it is
    a 2026 league environment shift; if not, it is selection (projections
    for the most valuable players were not regressed enough). Uses the
    CURRENT blend code on draft-day files (fix_*), because the draft-day
    code deflated rates for players missing from one or more systems.
    """
    import base
    rows = []
    for side in ("batting", "pitching"):
        p = base.build(side)
        vol = "pa" if side == "batting" else "ip"
        cats = ["hr", "r", "rbi", "sb"] if side == "batting" else ["w", "k", "sv"]
        for label, m in (("all projected, >=100 PA / >=20 IP", p[f"act_{vol}"] >= (100 if side == "batting" else 20)),
                         ("relevant set only", p["relevant"] & (p[f"act_{vol}"] > 0)),
                         ("non-relevant, >=100 PA / >=20 IP", ~p["relevant"] & (p[f"act_{vol}"] >= (100 if side == "batting" else 20)))):
            q = p[m & p[f"fix_{vol}"].gt(0)]
            r = {"side": side, "population": label, "n": len(q)}
            for st in cats:
                r[f"{st}_talent_pct"] = 100 * q[f"act_{st}"].sum() / (q[f"fix_{st}"] / q[f"fix_{vol}"] * q[f"act_{vol}"]).sum()
            if side == "batting":
                r["avg_diff_pts"] = 1000 * (q["act_h"].sum() / q["act_ab"].sum() - np.average(q["fix_avg"], weights=q["act_ab"]))
            else:
                r["era_diff"] = q["act_er"].sum() * 9 / q["act_ip"].sum() - np.average(q["fix_era"], weights=q["act_ip"])
            rows.append(r)
    t = pd.DataFrame(rows)
    c.save(t, "q6_environment_check")
    print(t.to_string())
    return t


if __name__ == "__main__":
    environment_check()
