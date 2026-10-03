"""
Q3: in-season rest-of-season (ROS) accuracy.

Part A, tool snapshots. ROS projection files exist in git at three in-season
commits: 2026-04-27 (2ea60b3), 2026-07-01 (5221d20) and 2026-07-03 (4509c69,
Steamer ROS refresh only). The final commit (136ba00) also holds ROS files,
but only ~7 games remained, so it is skipped. For each snapshot:
  - tool ROS   = CURRENT projections._true_ros_* on that commit's files
                 (Steamer ROS volume, rates blended Steamer .5 / ZiPS-DC .3 /
                 Depth Charts .2), auto-refresh disabled
  - steamer    = raw Steamer ROS
  - prorated   = draft-day tool projection x fraction of season remaining
  - ytd_pace   = season-to-date line x remaining/elapsed games
  - regressed  = rate (YTD + k x preseason rate)/(YTD vol + k), volume =
                 elapsed-weighted mix of prorated and pace volume; k per stat
                 is the value fitted in Part B
YTD at each snapshot comes from MLB Stats API date-range totals through the
day before the commit (the committed actuals CSVs exist only for Jul 1 and
Jul 3, and match the API to within one PA). Realized ROS = final - YTD.

Part B, weekly grid (Apr 12 to Aug 30): with only the preseason projection
and YTD stats, find (1) the optimal YTD weight w in
rate_ros = w x YTD_rate + (1 - w) x preseason_rate by date and stat, and
(2) the single pooled regression constant k per stat. This answers when YTD
stats start to carry weight.

Population: the draft-day relevant set (300 hitters / 250 pitchers).
"""
from __future__ import annotations

import subprocess
from datetime import date, timedelta

import numpy as np
import pandas as pd

import base
import common as c
import q1_preseason as q1

SNAPSHOTS = [("2026-04-27", "2ea60b3", "2026-04-26"),
             ("2026-07-01", "5221d20", "2026-06-30"),
             ("2026-07-03", "4509c69", "2026-07-02")]
GRID = ["2026-04-12", "2026-04-26", "2026-05-10", "2026-05-24", "2026-06-07",
        "2026-06-21", "2026-07-05", "2026-07-19", "2026-08-02", "2026-08-16",
        "2026-08-30"]
BAT = {"count": ["hr", "r", "rbi", "sb"], "vol": "pa"}
PIT = {"count": ["w", "k", "sv"], "vol": "ip"}


def tool_ros(sha: str, side: str) -> pd.DataFrame:
    fp = c.CACHE / f"toolros_{sha}_{side}.csv"
    if not fp.exists():
        snap = c.snapshot_dir(sha)
        code = f"""
import sys, warnings; warnings.filterwarnings('ignore')
sys.path.insert(0, {str(c.ME_DIR)!r})
import socket
socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(OSError('no net'))
from pathlib import Path
import data_fetcher
data_fetcher.PROJ_DIR = Path({str(snap / 'data' / 'projections')!r})
import projections
projections._refresh_steamer_ros_if_stale = lambda *a, **k: None
df = projections._true_ros_{'batting' if side == 'batting' else 'pitching'}()
df.to_csv({str(fp)!r}, index=False)
"""
        subprocess.run([c.PY, "-c", code], check=True)
    df = pd.read_csv(fp, low_memory=False)
    df = c.add_keys(df) if "xMLBAMID" in df.columns else df
    return df.drop_duplicates("key")


def steamer_ros(sha: str, side: str) -> pd.DataFrame:
    df = c.add_keys(c.git_csv(sha, f"data/projections/steamer_ros_{side}.csv"))
    return df.drop_duplicates("key")


def norm_proj(df: pd.DataFrame, side: str, pref: str) -> pd.DataFrame:
    if side == "batting":
        m = {"PA": "pa", "AB": "ab", "H": "h", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
             "pa": "pa", "ab": "ab", "h": "h", "hr": "hr", "r": "r", "rbi": "rbi", "sb": "sb"}
    else:
        m = {"IP": "ip", "W": "w", "SO": "k", "SV": "sv", "ER": "er", "H": "h", "BB": "bb",
             "ip": "ip", "w": "w", "k": "k", "sv": "sv", "er": "er", "h": "h", "bb": "bb",
             "era": "era", "whip": "whip", "ERA": "era", "WHIP": "whip"}
    out = pd.DataFrame({"key": df["key"]})
    for src, dst in m.items():
        if src in df.columns and f"{pref}_{dst}" not in out.columns:
            out[f"{pref}_{dst}"] = pd.to_numeric(df[src], errors="coerce").values
    if side == "pitching":
        if f"{pref}_er" not in out.columns or out[f"{pref}_er"].isna().all():
            out[f"{pref}_er"] = out[f"{pref}_era"] * out[f"{pref}_ip"] / 9
        out[f"{pref}_hbb"] = out[f"{pref}_whip"] * out[f"{pref}_ip"]
    return out


def team_games(ytd_bat: pd.DataFrame) -> float:
    return float(np.percentile(ytd_bat["g"], 97))


def panel_at(side: str, asof: str) -> tuple[pd.DataFrame, float]:
    """Relevant players with preseason (tool) line, YTD at asof, final, realized ROS."""
    p = q1.prep(side)
    vol = "pa" if side == "batting" else "ip"
    y = c.ytd(side, asof)
    yb = c.ytd("batting", asof)
    tg = team_games(yb)
    frac_rem = max(0.0, 1 - tg / 162.0)
    cols = ["pa", "ab", "h", "hr", "r", "rbi", "sb"] if side == "batting" else \
        ["ip", "w", "k", "sv", "er", "h", "bb"]
    yy = y[["key"] + cols].rename(columns={k: f"ytd_{k}" for k in cols})
    q = p.merge(yy, on="key", how="left")
    for k in cols:
        q[f"ytd_{k}"] = q[f"ytd_{k}"].fillna(0.0)
        q[f"ros_{k}"] = (q[f"act_{k}"] - q[f"ytd_{k}"]).clip(lower=0)
    if side == "pitching":
        q["ytd_hbb"] = q["ytd_h"] + q["ytd_bb"]
        q["ros_hbb"] = q["ros_h"] + q["ros_bb"]
        q["tool_er"] = q["tool_era"] * q["tool_ip"] / 9
        q["tool_hbb"] = q["tool_whip"] * q["tool_ip"]
    else:
        q["tool_h"] = q["tool_avg"] * q["tool_ab"]
    return q, frac_rem


def rate_cols(side):
    if side == "batting":
        return [("hr", "pa"), ("r", "pa"), ("rbi", "pa"), ("sb", "pa"), ("h", "ab")]
    return [("w", "ip"), ("k", "ip"), ("sv", "ip"), ("er", "ip"), ("hbb", "ip")]


# ---------------------------------------------------------------------------
# Part B: weekly grid
# ---------------------------------------------------------------------------

def grid_analysis():
    wrows, krows_data = [], {"batting": [], "pitching": []}
    ws = np.round(np.arange(0, 1.0001, 0.05), 2)
    for side in ("batting", "pitching"):
        for d in GRID:
            q, fr = panel_at(side, d)
            elapsed = 1 - fr
            for num, den in rate_cols(side):
                pre_rate = q[f"tool_{num}"] / q[f"tool_{den}"]
                yv = q[f"ytd_{den}"]
                ytd_rate = np.where(yv > 0, q[f"ytd_{num}"] / yv.replace(0, np.nan), pre_rate)
                rv = q[f"ros_{den}"]
                m = (rv > (30 if side == "batting" else 8)) & np.isfinite(pre_rate)
                y_true = q.loc[m, f"ros_{num}"].to_numpy(float)
                vv = rv[m].to_numpy(float)
                pr = pre_rate[m].to_numpy(float)
                yr = np.asarray(ytd_rate)[m.to_numpy()].astype(float)
                sse = [np.sum((vv * (w * yr + (1 - w) * pr) - y_true) ** 2) for w in ws]
                best = ws[int(np.argmin(sse))]
                wrows.append({"side": side, "date": d, "season_elapsed": round(elapsed, 2),
                              "stat": f"{num}/{den}", "n": int(m.sum()), "best_ytd_weight": best,
                              "gain_vs_preseason_pct": 100 * (1 - min(sse) / sse[0]),
                              "ytd_only_vs_preseason_pct": 100 * (1 - sse[-1] / sse[0])})
                krows_data[side].append((num, den, yv[m].to_numpy(float),
                                         q.loc[m, f"ytd_{num}"].to_numpy(float), pr, vv, y_true))
    wtab = pd.DataFrame(wrows)
    c.save(wtab, "q3_grid_ytd_weight")

    # pooled k per stat
    kgrid = np.array([0, 25, 50, 75, 100, 150, 200, 300, 400, 600, 800, 1200, 2000, 4000, 1e9])
    krows = []
    kbest = {}
    for side, lst in krows_data.items():
        stats = sorted(set((a, b) for a, b, *_ in lst), key=str)
        for num, den in stats:
            tot = np.zeros(len(kgrid))
            for (a, b, yv, yn, pr, vv, yt) in lst:
                if (a, b) != (num, den):
                    continue
                for i, k in enumerate(kgrid):
                    r = (yn + k * pr) / (yv + k) if k < 1e8 else pr
                    r = np.where((yv + k) > 0, r, pr)
                    tot[i] += np.sum((vv * r - yt) ** 2)
            i = int(np.argmin(tot))
            kbest[(side, num)] = kgrid[i]
            krows.append({"side": side, "stat": f"{num}/{den}",
                          "best_k_" + ("PA" if side == "batting" else "IP"): kgrid[i] if kgrid[i] < 1e8 else np.inf,
                          "gain_vs_preseason_only_pct": 100 * (1 - tot[i] / tot[-1]),
                          "gain_vs_ytd_only_pct": 100 * (1 - tot[i] / tot[0])})
    ktab = pd.DataFrame(krows)
    c.save(ktab, "q3_grid_regression_k")

    # playing time: optimal weight on YTD pace vs prorated preseason volume
    prow = []
    for side in ("batting", "pitching"):
        vol = "pa" if side == "batting" else "ip"
        for d in GRID:
            q, fr = panel_at(side, d)
            el = 1 - fr
            pro = q[f"tool_{vol}"] * fr
            pace = q[f"ytd_{vol}"] * fr / max(el, 1e-6)
            y = q[f"ros_{vol}"]
            sse = [np.sum((w * pace + (1 - w) * pro - y) ** 2) for w in ws]
            prow.append({"side": side, "date": d, "season_elapsed": round(el, 2),
                         "best_pace_weight": ws[int(np.argmin(sse))],
                         "rmse_prorated": c.rmse(pro, y), "rmse_pace": c.rmse(pace, y),
                         "rmse_best_mix": float(np.sqrt(min(sse) / len(y)))})
    ptab = pd.DataFrame(prow)
    c.save(ptab, "q3_grid_playing_time")
    print(wtab.to_string()); print(ktab.to_string()); print(ptab.to_string())
    return wtab, ktab, ptab, kbest


# ---------------------------------------------------------------------------
# Part A: tool snapshots
# ---------------------------------------------------------------------------

def snapshot_eval(kbest):
    rows, mixrows = [], []
    for label, sha, asof in SNAPSHOTS:
        for side in ("batting", "pitching"):
            q, fr = panel_at(side, asof)
            el = 1 - fr
            vol = "pa" if side == "batting" else "ip"
            t = norm_proj(tool_ros(sha, side), side, "trs")
            s = norm_proj(steamer_ros(sha, side), side, "srs")
            q = q.merge(t, on="key", how="left").merge(s, on="key", how="left")
            if side == "batting":
                q["trs_h"] = q["trs_h"] if "trs_h" in q.columns else np.nan
            cand = {}
            # tool + steamer: missing from ROS files -> zero remaining
            for pref, name in (("trs", "tool_ros"), ("srs", "steamer_ros")):
                d = {}
                for num, den in rate_cols(side) + [(vol, vol)]:
                    d[num] = q[f"{pref}_{num}"].fillna(0.0)
                if side == "batting":
                    d["ab"] = q[f"{pref}_ab"].fillna(0.0)
                cand[name] = d
            # prorated preseason
            cand["prorated_preseason"] = {num: q[f"tool_{num}"] * fr
                                          for num, _ in rate_cols(side) + [(vol, vol)]}
            if side == "batting":
                cand["prorated_preseason"]["ab"] = q["tool_ab"] * fr
            # ytd pace
            pf = fr / max(el, 1e-6)
            cand["ytd_pace"] = {num: q[f"ytd_{num}"] * pf for num, _ in rate_cols(side) + [(vol, vol)]}
            if side == "batting":
                cand["ytd_pace"]["ab"] = q["ytd_ab"] * pf
            # regressed blend
            pro_v = q[f"tool_{vol}"] * fr
            pace_v = q[f"ytd_{vol}"] * pf
            v = (1 - el) * pro_v + el * pace_v
            reg = {vol: v}
            for num, den in rate_cols(side):
                k = kbest.get((side, num), 300)
                pr = q[f"tool_{num}"] / q[f"tool_{den}"]
                yv = q[f"ytd_{den}"]
                r = (q[f"ytd_{num}"] + k * pr) / (yv + k)
                base_v = v if den == vol else v * (q["tool_ab"] / q["tool_pa"])
                reg[num] = r * base_v
                if den == "ab":
                    reg["ab"] = base_v
            cand["regressed_blend"] = reg

            for name, d in cand.items():
                r = {"snapshot": label, "side": side, "season_elapsed": round(el, 2),
                     "projection": name}
                r[f"rmse_{vol}"] = c.rmse(d[vol], q[f"ros_{vol}"])
                r[f"bias_{vol}"] = c.bias(d[vol], q[f"ros_{vol}"])
                cats = BAT["count"] if side == "batting" else PIT["count"]
                for st in cats:
                    r[f"rmse_{st}"] = c.rmse(d[st], q[f"ros_{st}"])
                if side == "batting":
                    pa_ok = q["ros_ab"] > 0
                    pred_avg = d["h"] / d["ab"].replace(0, np.nan)
                    r["rmse_avg_wAB"] = c.rmse(pred_avg[pa_ok], (q["ros_h"] / q["ros_ab"])[pa_ok], q["ros_ab"][pa_ok])
                    val = c.bat_sgp(pd.DataFrame({"hr": d["hr"], "r": d["r"], "rbi": d["rbi"],
                                                  "sb": d["sb"], "ab": d["ab"], "h": d["h"]}))
                    act = c.bat_sgp(pd.DataFrame({k: q[f"ros_{k}"] for k in ["hr", "r", "rbi", "sb", "ab", "h"]}))
                else:
                    ok = q["ros_ip"] > 0
                    era = d["er"] * 9 / d["ip"].replace(0, np.nan)
                    whip = d["hbb"] / d["ip"].replace(0, np.nan)
                    r["rmse_era_wIP"] = c.rmse(era[ok], (q["ros_er"] * 9 / q["ros_ip"])[ok], q["ros_ip"][ok])
                    r["rmse_whip_wIP"] = c.rmse(whip[ok], (q["ros_hbb"] / q["ros_ip"])[ok], q["ros_ip"][ok])
                    val = c.pit_sgp(pd.DataFrame({"w": d["w"], "k": d["k"], "sv": d["sv"],
                                                  "era": era.fillna(c.BASE_ERA), "whip": whip.fillna(c.BASE_WHIP),
                                                  "ip": d["ip"]}))
                    act = c.pit_sgp(pd.DataFrame({"w": q["ros_w"], "k": q["ros_k"], "sv": q["ros_sv"],
                                                  "era": (q["ros_er"] * 9 / q["ros_ip"].replace(0, np.nan)).fillna(c.BASE_ERA),
                                                  "whip": (q["ros_hbb"] / q["ros_ip"].replace(0, np.nan)).fillna(c.BASE_WHIP),
                                                  "ip": q["ros_ip"]}))
                r["value_spearman"] = c.spearman(val, act)
                r["value_rmse"] = c.rmse(val, act)
                rows.append(r)

            # Does mixing YTD rate into the tool ROS rate help?
            for num, den in rate_cols(side):
                tr = q[f"trs_{num}"] / q[f"trs_{den}"].replace(0, np.nan)
                yv = q[f"ytd_{den}"]
                yr = q[f"ytd_{num}"] / yv.replace(0, np.nan)
                rv = q[f"ros_{den}"]
                m = (rv > (30 if side == "batting" else 8)) & tr.notna() & yr.notna()
                ws = np.round(np.arange(0, 1.0001, 0.05), 2)
                sse = [np.sum((rv[m] * (w * yr[m] + (1 - w) * tr[m]) - q.loc[m, f"ros_{num}"]) ** 2) for w in ws]
                # alternative ROS rate weights: steamer-only rate vs tool blend rate
                srt = q[f"srs_{num}"] / q[f"srs_{den}"].replace(0, np.nan)
                m2 = m & srt.notna()
                sse_t = np.sum((rv[m2] * tr[m2] - q.loc[m2, f"ros_{num}"]) ** 2)
                sse_s = np.sum((rv[m2] * srt[m2] - q.loc[m2, f"ros_{num}"]) ** 2)
                prr = q[f"tool_{num}"] / q[f"tool_{den}"]
                sse_p = np.sum((rv[m2] * prr[m2] - q.loc[m2, f"ros_{num}"]) ** 2)
                mixrows.append({"snapshot": label, "side": side, "stat": f"{num}/{den}",
                                "n": int(m.sum()), "best_extra_ytd_weight": ws[int(np.argmin(sse))],
                                "gain_from_extra_ytd_pct": 100 * (1 - min(sse) / sse[0]),
                                "steamer_only_rate_vs_tool_rate_pct": 100 * (1 - sse_s / sse_t),
                                "preseason_rate_vs_tool_rate_pct": 100 * (1 - sse_p / sse_t)})
    tab = pd.DataFrame(rows)
    c.save(tab, "q3_snapshot_accuracy")
    mix = pd.DataFrame(mixrows)
    c.save(mix, "q3_snapshot_rate_mix")
    print(tab.to_string()); print(mix.to_string())
    return tab, mix


def run():
    w, k, pt, kbest = grid_analysis()
    tab, mix = snapshot_eval(kbest)
    return w, k, pt, tab, mix


if __name__ == "__main__":
    run()
