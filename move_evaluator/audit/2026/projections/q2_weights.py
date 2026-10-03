"""
Q2: is 45/35/20 (ATC/Steamer/ZiPS) the right talent blend, and is Depth
Charts the right playing-time source?

Talent weights are fitted on RATES with playing time held at the realized
value, so the fit isolates skill: for each stat the prediction is
sum_s w_s * rate_s * actual_volume, compared with the actual count
(AVG -> hits per AB, ERA -> ER per IP, WHIP -> H+BB per IP). Weights are
non-negative and sum to one, found by an exhaustive 0.05-step simplex grid.
Categories are pooled in SGP units (each category divided by its AYRL SGP
denominator) so the pooled fit weighs categories by roto importance.

Stability: player bootstrap (500 draws), repeated 5-fold player CV
(20 repeats), and leave-one-category-out.
"""
from __future__ import annotations

import itertools

import numpy as np
import pandas as pd

import common as c
import q1_preseason as q1

SYS3 = ["atc", "steamer", "zips"]
CURRENT = np.array([0.45, 0.35, 0.20])
EQUAL = np.array([1 / 3, 1 / 3, 1 / 3])
GRID = np.array([w for w in itertools.product(np.arange(0, 1.0001, 0.05), repeat=2)
                 if w[0] + w[1] <= 1.0001])
GRID = np.column_stack([GRID, 1 - GRID.sum(axis=1)]).clip(0, 1)
RNG = np.random.default_rng(2026)


def design(side: str) -> dict:
    """{cat: (X [n x 3], y [n], scale)} on players with real volume."""
    p = q1.prep(side)
    out = {}
    if side == "batting":
        q = p[p["act_pa"] >= 100]
        for st in ["hr", "r", "rbi", "sb"]:
            X = np.column_stack([q[f"{s}_{st}"] / q[f"{s}_pa"] * q["act_pa"] for s in SYS3])
            out[st] = (X, q[f"act_{st}"].to_numpy(float), c.SGP[st])
        X = np.column_stack([q[f"{s}_avg"] * q["act_ab"] for s in SYS3])
        out["avg"] = (X, q["act_h"].to_numpy(float), c.TEAM_AB * c.SGP["avg"])
    else:
        q = p[p["act_ip"] >= 20]
        for st in ["w", "k", "sv"]:
            X = np.column_stack([q[f"{s}_{st}"] / q[f"{s}_ip"] * q["act_ip"] for s in SYS3])
            out[st] = (X, q[f"act_{st}"].to_numpy(float), c.SGP[st])
        X = np.column_stack([q[f"{s}_era"] * q["act_ip"] / 9 for s in SYS3])
        out["era"] = (X, q["act_er"].to_numpy(float), c.TEAM_IP * c.SGP["era"] / 9)
        X = np.column_stack([q[f"{s}_whip"] * q["act_ip"] for s in SYS3])
        out["whip"] = (X, (q["act_h"] + q["act_bb"]).to_numpy(float), c.TEAM_IP * c.SGP["whip"])
    # ZiPS missing for one pitcher: fill with mean of the other two
    for k, (X, y, sc) in out.items():
        X = X.copy()
        bad = np.isnan(X[:, 2])
        X[bad, 2] = np.nanmean(X[bad, :2], axis=1)
        out[k] = (X, y, sc)
    return out


def sse_grid(X, y, idx=None):
    if idx is not None:
        X, y = X[idx], y[idx]
    pred = X @ GRID.T                                  # n x G
    return ((pred - y[:, None]) ** 2).sum(axis=0)      # G


def sse_w(X, y, w, idx=None):
    if idx is not None:
        X, y = X[idx], y[idx]
    return float(((X @ w - y) ** 2).sum())


def pooled(des, cats, idx=None):
    tot = np.zeros(len(GRID))
    for k in cats:
        X, y, sc = des[k]
        tot += sse_grid(X / sc, y / sc, idx)
    return tot


def run() -> dict:
    res = {}
    for side in ("batting", "pitching"):
        des = design(side)
        cats = list(des)
        n = len(next(iter(des.values()))[1])
        rows = []
        for k in cats + ["POOLED"]:
            if k == "POOLED":
                g = pooled(des, cats)
                cur = sum(sse_w(X / sc, y / sc, CURRENT) for X, y, sc in des.values())
                eq = sum(sse_w(X / sc, y / sc, EQUAL) for X, y, sc in des.values())
                singles = [sum(sse_w(X / sc, y / sc, np.eye(3)[i]) for X, y, sc in des.values())
                           for i in range(3)]
            else:
                X, y, sc = des[k]
                g = sse_grid(X, y)
                cur, eq = sse_w(X, y, CURRENT), sse_w(X, y, EQUAL)
                singles = [sse_w(X, y, np.eye(3)[i]) for i in range(3)]
            b = GRID[np.argmin(g)]
            rows.append({"cat": k, "w_atc": b[0], "w_steamer": b[1], "w_zips": b[2],
                         "in_sample_gain_vs_current_pct": 100 * (1 - g.min() / cur),
                         "equal_vs_current_pct": 100 * (1 - eq / cur),
                         "atc_only_vs_current_pct": 100 * (1 - singles[0] / cur),
                         "steamer_only_vs_current_pct": 100 * (1 - singles[1] / cur),
                         "zips_only_vs_current_pct": 100 * (1 - singles[2] / cur)})
        fit = pd.DataFrame(rows)
        c.save(fit, f"q2_weights_fit_{side}")

        # bootstrap pooled weights
        bw = []
        for _ in range(500):
            idx = RNG.integers(0, n, n)
            bw.append(GRID[np.argmin(pooled(des, cats, idx))])
        bw = np.array(bw)
        boot = pd.DataFrame({"system": SYS3, "mean": bw.mean(0),
                             "p05": np.percentile(bw, 5, axis=0),
                             "p95": np.percentile(bw, 95, axis=0),
                             "share_draws_weight_ge_0.5": (bw >= 0.5).mean(0)})
        c.save(boot, f"q2_weights_bootstrap_{side}")

        # repeated 5-fold CV: out-of-sample SSE of fitted vs current vs equal
        cv = {"fitted": 0.0, "current": 0.0, "equal": 0.0, "shrunk_half": 0.0}
        for rep in range(20):
            perm = RNG.permutation(n)
            folds = np.array_split(perm, 5)
            for f in folds:
                tr = np.setdiff1d(perm, f)
                w = GRID[np.argmin(pooled(des, cats, tr))]
                wsh = 0.5 * w + 0.5 * CURRENT
                for name, ww in (("fitted", w), ("current", CURRENT), ("equal", EQUAL),
                                 ("shrunk_half", wsh)):
                    cv[name] += sum(sse_w(X / sc, y / sc, ww, f) for X, y, sc in des.values())
        cvt = pd.DataFrame([{"blend": k, "oos_sse_vs_current_pct": 100 * (1 - v / cv["current"])}
                            for k, v in cv.items()])
        c.save(cvt, f"q2_weights_cv_{side}")

        # leave-one-category-out
        lo = []
        for k in cats:
            others = [x for x in cats if x != k]
            w = GRID[np.argmin(pooled(des, others))]
            X, y, sc = des[k]
            lo.append({"held_out": k, "w_atc": w[0], "w_steamer": w[1], "w_zips": w[2],
                       "heldout_gain_vs_current_pct": 100 * (1 - sse_w(X, y, w) / sse_w(X, y, CURRENT))})
        loco = pd.DataFrame(lo)
        c.save(loco, f"q2_weights_loco_{side}")
        print(side, f"n={n}")
        print(fit.to_string()); print(boot.to_string()); print(cvt.to_string()); print(loco.to_string())
        res[side] = (fit, boot, cvt, loco)

    # Playing time: which PA/IP source, and does a mix beat Depth Charts?
    rows = []
    for side in ("batting", "pitching"):
        p = q1.prep(side)
        vol = "pa" if side == "batting" else "ip"
        srcs = ["atc", "steamer", "zips", "depthcharts"]
        V = np.column_stack([p[f"{s}_{vol}"].fillna(p[f"depthcharts_{vol}"]) for s in srcs])
        y = p[f"act_{vol}"].to_numpy(float)
        g4 = np.array([w for w in itertools.product(np.arange(0, 1.0001, 0.1), repeat=3)
                       if sum(w) <= 1.0001])
        g4 = np.column_stack([g4, 1 - g4.sum(1)]).clip(0, 1)
        sse = ((V @ g4.T - y[:, None]) ** 2).sum(0)
        best = g4[np.argmin(sse)]
        dc = ((V[:, 3] - y) ** 2).sum()
        # CV of the PT mix
        cvs = {"fitted_mix": 0.0, "depthcharts": 0.0, "steamer": 0.0, "atc": 0.0,
               "mean_atc_steamer": 0.0}
        n = len(y)
        for rep in range(20):
            perm = RNG.permutation(n)
            for f in np.array_split(perm, 5):
                tr = np.setdiff1d(perm, f)
                w = g4[np.argmin(((V[tr] @ g4.T - y[tr, None]) ** 2).sum(0))]
                cvs["fitted_mix"] += ((V[f] @ w - y[f]) ** 2).sum()
                cvs["depthcharts"] += ((V[f, 3] - y[f]) ** 2).sum()
                cvs["steamer"] += ((V[f, 1] - y[f]) ** 2).sum()
                cvs["atc"] += ((V[f, 0] - y[f]) ** 2).sum()
                cvs["mean_atc_steamer"] += ((V[f, :2].mean(1) - y[f]) ** 2).sum()
        for k, v in cvs.items():
            rows.append({"side": side, "pt_source": k, "oos_rmse": np.sqrt(v / (20 * n)),
                         "oos_mse_vs_depthcharts_pct": 100 * (1 - v / cvs["depthcharts"])})
        rows.append({"side": side, "pt_source": "in-sample best mix "
                     + "/".join(f"{s}={w:.1f}" for s, w in zip(srcs, best)),
                     "oos_rmse": np.sqrt(sse.min() / n),
                     "oos_mse_vs_depthcharts_pct": 100 * (1 - sse.min() / dc)})
    ptt = pd.DataFrame(rows)
    c.save(ptt, "q2_pt_sources")
    print(ptt.to_string())

    # End-to-end: tool rates x alternative PT, counting-stat RMSE and SGP rank
    rows = []
    for side in ("batting", "pitching"):
        p = q1.prep(side)
        vol = "pa" if side == "batting" else "ip"
        cats = ["hr", "r", "rbi", "sb"] if side == "batting" else ["w", "k", "sv"]
        alts = {"depthcharts (tool)": p[f"depthcharts_{vol}"],
                "steamer": p[f"steamer_{vol}"], "atc": p[f"atc_{vol}"],
                "mean_atc_steamer": (p[f"atc_{vol}"] + p[f"steamer_{vol}"]) / 2}
        for name, v in alts.items():
            sc = v / p[f"tool_{vol}"]
            r = {"side": side, "pt_source_with_tool_rates": name}
            for st in cats:
                r[f"rmse_{st}"] = c.rmse(p[f"tool_{st}"] * sc, p[f"act_{st}"])
            # value rank
            d = pd.DataFrame({k: p[f"tool_{k}"] * (sc if k in cats or k in ("ab", "h", "ip") else 1)
                              for k in (["hr", "r", "rbi", "sb", "ab", "avg"] if side == "batting"
                                        else ["w", "k", "sv", "ip", "era", "whip"])})
            if side == "batting":
                d["h"] = d["avg"] * d["ab"]
                val = c.bat_sgp(d)
            else:
                val = c.pit_sgp(d)
            r["sgp_spearman"] = c.spearman(val, p["act_sgp"])
            r["sgp_rmse"] = c.rmse(val, p["act_sgp"])
            rows.append(r)
    e2e = pd.DataFrame(rows)
    c.save(e2e, "q2_end_to_end_pt")
    print(e2e.to_string())
    res["pt"] = ptt
    res["e2e"] = e2e
    return res


if __name__ == "__main__":
    run()
