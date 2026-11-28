"""
run_all.py: six-season (2021 to 2026) backtest of the swap verdict and the
FAAB unit price. Regenerates every table behind FINDINGS.md.

Run:  /opt/anaconda3/bin/python3 move_evaluator/audit/2026/six_season/run_all.py

Writes tables/*.csv, tables.md and key_numbers.json in this folder and
nothing anywhere else. The first run downloads about 2,000 MLB Stats API
game logs into cache/ (about 90 seconds); later runs take about 65 seconds.

Analysis only. The constants under test are written out below, so the
tables do not move while move_value.py is being edited: the three constants
as committed on October 3 2026 (commit cc72fda), and the smoothed FAAB
schedule that replaced the step schedule in the working tree on November 27
2026. move_value.py is also imported, read-only, to report what it holds at
run time; a FAAB schedule that matches neither pinned version is scored as
an extra row. No other model code is imported except league_config (dates).
"""
from __future__ import annotations

import json
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import data_layer as dl  # noqa: E402
import features as ft  # noqa: E402

warnings.filterwarnings("ignore")

THR = 0.25            # a swap counts for direction only if it moved at least this many SGP
B_POOLED = 2000
B_CELL = 1000
YEARS = dl.YEARS

# The constants under test: move_value.py as committed on October 3 2026.
SHIPPED_W = 0.5                                   # PACE_WEIGHT_MAX
SHIPPED_FULL = (100.0, 30.0)                      # PACE_FULL_SAMPLE: PA, IP
SHIPPED_LAMBDA = [(18.0, 0.15), (8.0, 0.05), (0.0, 0.0)]   # LAMBDA_SCHEDULE: (min weeks left, SGP per unit), steps
# The November 27 2026 rework in the working tree: the same constant now holds
# anchor points joined by straight lines, with a floor (move_value.sgp_per_unit).
NOV_ANCHORS = [(18.0, 0.15), (13.0, 0.05), (4.0, 0.02)]
NOV_FLOOR = 0.02
ANCHOR_WEEKS = (18.0, 13.0, 4.0)
STEP_LABEL = "October step (0.15 / 0.05 / 0)"
NOV_LABEL = "November anchors (0.15 at 18 weeks, 0.05 at 13, 0.02 at 4; floor 0.02)"

try:                                              # what the file holds right now, for the record
    import move_value as mv  # noqa: E402
    LIVE = {"PACE_WEIGHT_MAX": mv.PACE_WEIGHT_MAX, "PACE_FULL_SAMPLE": dict(mv.PACE_FULL_SAMPLE),
            "LAMBDA_SCHEDULE": [list(x) for x in mv.LAMBDA_SCHEDULE], "LAMBDA_FLOOR": getattr(mv, "LAMBDA_FLOOR", None)}
except Exception as exc:                          # the file may be mid-edit in another session
    LIVE = {"error": repr(exc)}
W_GRID = [round(x, 1) for x in np.arange(0, 1.01, 0.1)]
FULL_GRID = {"25 PA / 7.5 IP": (25.0, 7.5), "50 / 15": (50.0, 15.0), "100 / 30 (shipped)": (100.0, 30.0),
             "200 / 60": (200.0, 60.0), "400 / 120": (400.0, 120.0), "no ramp": (None, None)}
MONTHS = ["Mar-Apr", "May", "Jun", "Jul", "Aug", "Sep-Oct"]
KEY: dict = {}


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------
def spearman(a, b) -> float:
    if len(a) < 3:
        return np.nan
    ra, rb = rankdata(a), rankdata(b)
    sa, sb = ra.std(), rb.std()
    if sa == 0 or sb == 0:
        return np.nan
    return float(((ra - ra.mean()) * (rb - rb.mean())).mean() / (sa * sb))


def dir_acc(est, y) -> float:
    m = np.abs(y) >= THR
    return float((np.sign(est[m]) == np.sign(y[m])).mean()) if m.any() else np.nan


def cluster_sets(clusters, B: int, seed: int) -> list[np.ndarray]:
    """Bootstrap resamples that keep each team-season's moves together."""
    rng = np.random.default_rng(seed)
    codes, inv = np.unique(np.asarray(clusters), return_inverse=True)
    members = [np.flatnonzero(inv == i) for i in range(len(codes))]
    return [np.concatenate([members[i] for i in rng.integers(0, len(codes), len(codes))]) for _ in range(B)]


class Boot:
    """Direction accuracy and rank correlation with 90% intervals."""

    def __init__(self, y, clusters, B: int = B_POOLED, seed: int = 11):
        self.y = np.asarray(y, float)
        self.sets = cluster_sets(clusters, B, seed)

    def point(self, est):
        return dir_acc(est, self.y), spearman(est, self.y)

    def dist(self, est):
        acc, rho = np.empty(len(self.sets)), np.empty(len(self.sets))
        for i, idx in enumerate(self.sets):
            acc[i] = dir_acc(est[idx], self.y[idx])
            rho[i] = spearman(est[idx], self.y[idx])
        return acc, rho

    def row(self, est, with_rho: bool = True) -> dict:
        a, r = self.point(est)
        da, dr = self.dist(est)
        out = {"swaps": len(self.y), "scored for direction": int((np.abs(self.y) >= THR).sum()),
               "direction right": a, "dir lo": np.nanpercentile(da, 5), "dir hi": np.nanpercentile(da, 95)}
        if with_rho:
            out.update({"rank corr": r, "corr lo": np.nanpercentile(dr, 5), "corr hi": np.nanpercentile(dr, 95)})
        else:
            out.update({"rank corr": np.nan, "corr lo": np.nan, "corr hi": np.nan})
        return out

    def diff(self, est_a, est_b) -> dict:
        """a minus b, paired on the same resamples."""
        aa, ra = self.dist(est_a)
        ab, rb = self.dist(est_b)
        pa, pr = self.point(est_a), self.point(est_b)
        return {"direction diff": pa[0] - pr[0], "dir diff lo": np.nanpercentile(aa - ab, 5),
                "dir diff hi": np.nanpercentile(aa - ab, 95), "P(direction higher)": float(np.nanmean(aa > ab)),
                "corr diff": pa[1] - pr[1], "corr diff lo": np.nanpercentile(ra - rb, 5),
                "corr diff hi": np.nanpercentile(ra - rb, 95), "P(corr higher)": float(np.nanmean(ra > rb))}


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
class Report:
    def __init__(self):
        self.parts: list[str] = ["# Six-season backtest: all tables\n",
                                 "Generated by `run_all.py`. Intervals are 90% bootstrap intervals that resample "
                                 "team-seasons (one manager's season of moves stays together). SGP uses the "
                                 "denominators in `data/league_history/sgp_denominators.json`.\n"]

    def section(self, title: str):
        self.parts.append(f"\n## {title}\n")
        print(f"\n=== {title} ===")

    def table(self, name: str, title: str, df: pd.DataFrame, note: str = "", floatfmt: str = ".3f", index: bool = False):
        df.to_csv(dl.TABLES / f"{name}.csv", index=index)
        md = df.to_markdown(index=index, floatfmt=floatfmt)
        self.parts.append(f"\n### {title}\n\n" + (note + "\n\n" if note else "") + md + f"\n\n(`tables/{name}.csv`)\n")
        print(f"\n-- {title}\n{df.to_string(index=index, float_format=lambda v: format(v, floatfmt))}")

    def write(self):
        (HERE / "tables.md").write_text("\n".join(self.parts))


def pct(x):
    return None if x is None or pd.isna(x) else round(100 * float(x), 1)


# ---------------------------------------------------------------------------
# 0. Coverage and the stand-in projection
# ---------------------------------------------------------------------------
def coverage(ctx: ft.Ctx, pdt: ft.Panel, sw: pd.DataFrame, adds: pd.DataFrame, R: Report):
    R.section("0. Data coverage and limits")
    rows = []
    rep = ctx.id_report
    acts = ctx.tx[ctx.tx.action.isin(["Add", "Drop"])]
    for y in YEARS:
        mvy = ctx.moves[ctx.moves.year == y]
        ay = acts[acts.year == y]
        ry = rep[rep.year == y]
        p = pdt.df[pdt.df.year == y]
        other_season = ry.matched_on.str.startswith("roster") & (ry.matched_on != f"roster {y}")
        rows.append({
            "season": y, "AYRL teams": ctx.n_teams[y],
            "adds": len(mvy), "paid adds": int((mvy.bid > 0).sum()), "units bid": int(mvy.bid.sum()),
            "swaps (1 add, 1 drop)": int((mvy.kind == "swap").sum()),
            "adds with 2+ players moved (not paired)": int((mvy.kind == "multi").sum()),
            "swaps scored": int((sw.year == y).sum()),
            "swaps of 0.25+ SGP": int(((sw.year == y) & (sw.y.abs() >= THR)).sum()),
            "players added or dropped": len(ry),
            "names with no MLB id": int((ry.matched_on == "unmatched").sum()),
            "matched by hand or search": int(ry.matched_on.isin(["hand-checked table", "people search"]).sum()),
            "on another season's roster only": int(other_season.sum()),
            "add/drop rows scored": len(p), "add/drop rows in log": len(ay),
            "rows with no MLB game that season": int((p.games_season == 0).sum()),
            "rows with no 3-year history": int((~p.has_hist).sum()),
        })
    t = pd.DataFrame(rows)
    tot = {c: (t[c].sum() if c not in ("season", "AYRL teams") else "") for c in t.columns}
    tot["season"] = "all"
    t = pd.concat([t, pd.DataFrame([tot])], ignore_index=True)
    R.table("t0_coverage", "Coverage by season", t.T.reset_index().rename(columns={"index": ""}).pipe(
        lambda d: d.set_axis(["measure"] + [str(v) for v in d.iloc[0, 1:]], axis=1).iloc[1:]),
        note="A swap is a CBS transaction with exactly one Add and one Drop. Game-log fetch failures: "
             f"{len(ctx.failed)}.", floatfmt=".0f")
    KEY["coverage"] = {"adds": int(len(ctx.moves)), "paid_adds": int((ctx.moves.bid > 0).sum()),
                       "swaps": int((ctx.moves.kind == "swap").sum()), "swaps_scored": int(len(sw)),
                       "swaps_scored_direction": int((sw.y.abs() >= THR).sum()),
                       "unmatched_player_seasons": int((rep.matched_on == "unmatched").sum()),
                       "player_seasons": int(len(rep)), "failed_fetches": len(ctx.failed),
                       "teams": {int(y): int(n) for y, n in ctx.n_teams.items()}}
    um = rep[rep.matched_on.isin(["unmatched", "people search", "hand-checked table"])].sort_values(["year", "player"])
    um.to_csv(dl.TABLES / "t0_id_exceptions.csv", index=False)
    b = pd.DataFrame([{"season": y, **{k: v for k, v in ctx.base[y].items()}} for y in YEARS])
    R.table("t0_rate_baselines", "Rate baselines used for AVG, ERA and WHIP (measured on each season)", b,
            note="AB-weighted AVG of the top 14 x teams hitters by PA; IP-weighted ERA and WHIP of the top "
                 "9 x teams pitchers by IP. sgp_engine's fallback constants are .251, 3.90 and 1.225.")


def standin_check(ctx: ft.Ctx, pdt: ft.Panel, R: Report):
    R.section("0b. How good is the stand-in projection?")
    df = pdt.df
    rows = []
    for lab, mk in [("Added players, all seasons", (df.action == "Add").values),
                    ("Dropped players, all seasons", (df.action == "Drop").values),
                    ("Added players, 2026", ((df.action == "Add") & (df.year == 2026)).values),
                    ("Added players, before June 1", ((df.action == "Add") & (df.month.isin(["Mar-Apr", "May"]))).values),
                    ("Added players, June 1 on", ((df.action == "Add") & (~df.month.isin(["Mar-Apr", "May"]))).values)]:
        real = pdt.m["real"][mk].sum(1)
        rows.append({"sample": lab, "n": int(mk.sum()),
                     "stand-in projection: rank corr with result": spearman(pdt.m["proj"][mk].sum(1), real),
                     "current pace: rank corr with result": spearman(pdt.m["pace"][mk].sum(1), real),
                     "mean projected SGP": pdt.m["proj"][mk].sum(1).mean(), "mean pace SGP": pdt.m["pace"][mk].sum(1).mean(),
                     "mean realized SGP": real.mean()})
    R.table("t0b_standin_player_level", "Ranking single players (rest-of-season SGP)", pd.DataFrame(rows),
            note="The 2026 audit measured the tool's own projections at 0.40 to 0.44 on 2026 adds and current "
                 "pace at 0.36.")

    # Against the audit's reconstruction of the tool's real 2026 estimates
    p = dl.ME_DIR / "audit" / "2026" / "decisions" / "tables" / "all_adds_scored.csv"
    if p.exists():
        a = pd.read_csv(p)
        a["date"] = pd.to_datetime(a["date"]).dt.date
        mine = df[(df.action == "Add") & (df.year == 2026)].copy()
        mine["proj_total"] = pdt.m["proj"][mine.index].sum(1)
        mine["real_total"] = pdt.m["real"][mine.index].sum(1)
        j = mine.merge(a, left_on=["date", "team", "player"], right_on=["date", "team", "player_in"], how="inner")
        j = j.dropna(subset=["est_ros_in"])
        t = pd.DataFrame([{
            "2026 adds matched to the audit's table": len(j),
            "tool's projection (audit) vs result": spearman(j.est_ros_in.values, j.real_total.values),
            "stand-in vs result": spearman(j.proj_total.values, j.real_total.values),
            "stand-in vs tool's projection": spearman(j.proj_total.values, j.est_ros_in.values),
            "my realized vs audit's realized": spearman(j.real_total.values, j.realized_in.values)}])
        R.table("t0b_standin_vs_tool_2026", "Stand-in against the tool's real 2026 projections (same adds)", t)
        KEY["standin_vs_tool_2026_adds"] = {k: (round(float(v), 3) if isinstance(v, float) else int(v)) for k, v in t.iloc[0].items()}

    # Against the Steamer full-season file on disk (2026)
    rows = []
    for side, f, cols in [("batting", "steamer_batting.csv", {"PA": "pa", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb", "AVG": "avg"}),
                          ("pitching", "steamer_pitching.csv", {"IP": "ip", "W": "w", "SO": "k", "SV": "sv", "ERA": "era", "WHIP": "whip"})]:
        fp = dl.DATA / "projections" / f
        if not fp.exists():
            continue
        s = pd.read_csv(fp, usecols=lambda c: c in list(cols) + ["xMLBAMID"]).dropna(subset=["xMLBAMID"])
        s["xMLBAMID"] = s.xMLBAMID.astype(int)
        s = s.drop_duplicates("xMLBAMID").set_index("xMLBAMID")
        pids = sorted({pid for (y, k, sd), pid in ctx.ids.items() if y == 2026 and sd == side and pid in s.index})
        mine = pd.DataFrame([ctx.proj.line(pid, side, 2026) for pid in pids], index=pids)
        for sc, mc in cols.items():
            rows.append({"side": side, "stat": sc, "players": len(pids),
                         "rank corr, stand-in vs Steamer": spearman(mine[mc].values, s.loc[pids, sc].values),
                         "stand-in mean": mine[mc].mean(), "Steamer mean": s.loc[pids, sc].mean()})
    if rows:
        R.table("t0b_standin_vs_steamer_2026", "Stand-in against the Steamer full-season file on disk (2026 players who were added or dropped)",
                pd.DataFrame(rows))


# ---------------------------------------------------------------------------
# 1. Swaps
# ---------------------------------------------------------------------------
def delta(pin, pout, **kw):
    return ft.blend_est(pin, **kw) - ft.blend_est(pout, **kw)


def swap_rules(sw, pin, pout) -> dict:
    r = {"Projection only (stand-in)": delta(pin, pout, wmax=0.0)}
    r["Current pace only"] = delta(pin, pout, wmax=1.0, full_bat=None, full_pit=None)
    r[f"Shipped: pace up to {SHIPPED_W} at {SHIPPED_FULL[0]:.0f} PA / {SHIPPED_FULL[1]:.0f} IP"] = \
        delta(pin, pout, wmax=SHIPPED_W, full_bat=SHIPPED_FULL[0], full_pit=SHIPPED_FULL[1])
    for w in (0.25, 0.75, 1.0):
        r[f"Pace up to {w} at 100 PA / 30 IP"] = delta(pin, pout, wmax=w)
    for w in (0.25, 0.5, 0.75):
        r[f"Flat blend, pace weight {w}"] = delta(pin, pout, wmax=w, full_bat=None, full_pit=None)
    r["Shipped, with today's 50 PA / 10 IP floor on year-to-date stats"] = \
        delta(pin, pout, wmax=SHIPPED_W, full_bat=SHIPPED_FULL[0], full_pit=SHIPPED_FULL[1], floor=(50.0, 10.0))
    r["Always say the add is better"] = np.ones(len(sw))
    return r


def base_rate(sw, R: Report):
    R.section("1a. Base rate: how often the added player beat the dropped player")
    rows = []
    for lab, g in [(str(y), sw[sw.year == y]) for y in YEARS] + [("all six", sw), ("2022 to 2026", sw[sw.year >= 2022])]:
        y = g.y.values
        bt = Boot(y, g.cluster.values, B_CELL if lab not in ("all six", "2022 to 2026") else B_POOLED, seed=3)
        row = bt.row(np.ones(len(y)), with_rho=False)
        sets = bt.sets
        share_all = [(y[i] > 0).mean() for i in sets]
        mean_b = [y[i].mean() for i in sets]
        rows.append({"season": lab, "swaps": len(g), "of 0.25+ SGP": row["scored for direction"],
                     "add was better": row["direction right"], "lo": row["dir lo"], "hi": row["dir hi"],
                     "add was better, every swap counted": float((y > 0).mean()),
                     "lo ": np.percentile(share_all, 5), "hi ": np.percentile(share_all, 95),
                     "mean gain (SGP)": y.mean(), "gain lo": np.percentile(mean_b, 5), "gain hi": np.percentile(mean_b, 95),
                     "median gain": float(np.median(y))})
    t = pd.DataFrame(rows)
    R.table("t1a_base_rate", "Share of swaps where the add out-produced the drop over the rest of the season", t)
    KEY["base_rate"] = {r["season"]: {"n": int(r["of 0.25+ SGP"]), "share": round(r["add was better"], 3),
                                      "lo": round(r["lo"], 3), "hi": round(r["hi"], 3)} for _, r in t.iterrows()}
    # by team, to show how concentrated the sample is
    m = sw[sw.y.abs() >= THR]
    bt = m.groupby("team").y.agg(swaps="size", add_better=lambda s: (s > 0).mean(), mean_gain="mean").reset_index() \
        .sort_values("swaps", ascending=False)
    bt["share of sample"] = bt.swaps / bt.swaps.sum()
    R.table("t1a_base_rate_by_team", "Same, by AYRL team (swaps of 0.25+ SGP, all seasons)", bt)
    mm = m.assign(month=pd.Categorical(m.month, MONTHS, ordered=True)).groupby("month", observed=True).y \
        .agg(swaps="size", add_better=lambda s: (s > 0).mean(), mean_gain="mean").reset_index()
    R.table("t1a_base_rate_by_month", "Same, by month of the move (all seasons)", mm)
    sd = m.groupby("in_side").y.agg(swaps="size", add_better=lambda s: (s > 0).mean(), mean_gain="mean").reset_index()
    R.table("t1a_base_rate_by_side", "Same, hitters and pitchers", sd)


def swaps_pooled(sw, pin, pout, R: Report) -> dict:
    R.section("1b. Swap rules, all six seasons pooled")
    y = sw.y.values
    bt = Boot(y, sw.cluster.values, B_POOLED, seed=11)
    rules = swap_rules(sw, pin, pout)
    rows = [{"rule": k, **bt.row(e, with_rho=(k != "Always say the add is better"))} for k, e in rules.items()]
    t = pd.DataFrame(rows)
    R.table("t1b_swap_rules_pooled", f"Direction accuracy and rank correlation, {len(sw)} swaps", t,
            note="Direction is scored on swaps whose realized difference was at least 0.25 SGP either way.")
    KEY["swap_rules_pooled"] = {r["rule"]: {"dir": round(r["direction right"], 3), "dir_ci": [round(r["dir lo"], 3), round(r["dir hi"], 3)],
                                            "rho": None if pd.isna(r["rank corr"]) else round(r["rank corr"], 3),
                                            "rho_ci": None if pd.isna(r["rank corr"]) else [round(r["corr lo"], 3), round(r["corr hi"], 3)]}
                                for _, r in t.iterrows()}
    ship = [k for k in rules if k.startswith("Shipped")][0]
    pairs = [(ship, "Projection only (stand-in)"), (ship, "Current pace only"), (ship, "Always say the add is better"),
             (ship, "Shipped, with today's 50 PA / 10 IP floor on year-to-date stats"),
             ("Pace up to 1.0 at 100 PA / 30 IP", ship), ("Pace up to 0.75 at 100 PA / 30 IP", ship),
             ("Pace up to 1.0 at 100 PA / 30 IP", "Always say the add is better"),
             ("Current pace only", "Always say the add is better")]
    drows = [{"rule A": a, "rule B": b, **bt.diff(rules[a], rules[b])} for a, b in pairs]
    d = pd.DataFrame(drows)
    d.loc[d["rule B"] == "Always say the add is better", ["corr diff", "corr diff lo", "corr diff hi", "P(corr higher)"]] = np.nan
    R.table("t1b_swap_rule_differences", "Paired differences (A minus B) on the same resamples", d)
    KEY["swap_rule_differences"] = [{k: (round(float(v), 3) if isinstance(v, (float, np.floating)) and not pd.isna(v) else (None if isinstance(v, float) else v))
                                     for k, v in r.items()} for r in drows]

    # bias
    b = pd.DataFrame([{
        "player": lab, "n": len(p), "stand-in projection": p.m["proj"].sum(1).mean(),
        "current pace (flat)": p.m["pace"].sum(1).mean(),
        "shipped blend": ft.blend_est(p).mean(), "realized": p.m["real"].sum(1).mean(),
        "projection minus realized": p.m["proj"].sum(1).mean() - p.m["real"].sum(1).mean()}
        for lab, p in [("Added", pin), ("Dropped", pout)]])
    R.table("t1b_bias", "Mean rest-of-season SGP, estimated and realized, for the two sides of a swap", b)
    KEY["bias"] = {r["player"]: {"proj": round(r["stand-in projection"], 2), "real": round(r["realized"], 2)} for _, r in b.iterrows()}
    return rules


def swaps_by_cell(sw, rules: dict, R: Report):
    R.section("1c. Swap rules by season and by month")
    pick = ["Projection only (stand-in)", "Current pace only", [k for k in rules if k.startswith("Shipped")][0],
            "Pace up to 1.0 at 100 PA / 30 IP", "Always say the add is better"]
    short = {pick[0]: "projection only", pick[1]: "pace only", pick[2]: "shipped blend",
             pick[3]: "pace up to 1.0", pick[4]: "always add (base rate)"}
    for name, col, order in [("season", "year", YEARS), ("month", "month", MONTHS)]:
        drows, rrows, long = [], [], []
        for v in order:
            mk = (sw[col] == v).values
            y = sw.y.values[mk]
            bt = Boot(y, sw.cluster.values[mk], B_CELL, seed=5)
            dr = {name: v, "swaps": int(mk.sum()), "scored": int((np.abs(y) >= THR).sum())}
            rr = {name: v, "swaps": int(mk.sum())}
            for k in pick:
                row = bt.row(rules[k][mk], with_rho=(k != pick[4]))
                dr[short[k]] = row["direction right"]
                if k != pick[4]:
                    rr[short[k]] = row["rank corr"]
                long.append({name: v, "rule": short[k], **row})
            drows.append(dr)
            rrows.append(rr)
        pd.DataFrame(long).to_csv(dl.TABLES / f"t1c_swaps_by_{name}_with_intervals.csv", index=False)
        R.table(f"t1c_direction_by_{name}", f"Direction right, by {name}", pd.DataFrame(drows),
                note=f"Intervals for every cell are in `tables/t1c_swaps_by_{name}_with_intervals.csv`.")
        R.table(f"t1c_rank_corr_by_{name}", f"Rank correlation with the realized difference, by {name}", pd.DataFrame(rrows))
        KEY[f"swaps_by_{name}"] = {str(r[name]): {k: (round(float(v), 3) if isinstance(v, (float, np.floating)) else int(v))
                                                 for k, v in r.items() if k != name} for r in drows}
        KEY[f"swaps_rho_by_{name}"] = {str(r[name]): {k: (round(float(v), 3) if isinstance(v, (float, np.floating)) else int(v))
                                                     for k, v in r.items() if k != name} for r in rrows}
    # early / late, hitters / pitchers
    rows = []
    early = sw.month.isin(["Mar-Apr", "May"]).values
    bat = (sw.in_side == "batting").values
    for lab, mk in [("Before June 1", early), ("June 1 on", ~early), ("Hitter swaps", bat), ("Pitcher swaps", ~bat),
                    ("Hitters, before June 1", bat & early), ("Hitters, June 1 on", bat & ~early),
                    ("Pitchers, before June 1", ~bat & early), ("Pitchers, June 1 on", ~bat & ~early),
                    ("Trade Winds", (sw.team == "Trade Winds").values), ("Every other team", (sw.team != "Trade Winds").values),
                    ("15-team seasons (2021 to 2023)", (sw.year <= 2023).values), ("12 or 13 teams (2024 to 2026)", (sw.year >= 2024).values)]:
        y = sw.y.values[mk]
        bt = Boot(y, sw.cluster.values[mk], B_CELL, seed=7)
        for k in pick:
            row = bt.row(rules[k][mk], with_rho=(k != pick[4]))
            rows.append({"slice": lab, "rule": short[k], **row})
    t = pd.DataFrame(rows)
    R.table("t1c_swaps_by_slice", "Slices: time of year, hitters and pitchers, Trade Winds, league size", t)
    sp = []
    for lab, mk0 in [("before June 1", early), ("June 1 on", ~early)]:
        for k in (pick[0], pick[2], pick[3]):
            row = {"period": lab, "rule": short[k]}
            for yr in YEARS:
                mk = mk0 & (sw.year == yr).values
                row[str(yr)] = spearman(rules[k][mk], sw.y.values[mk])
            row["seasons above zero"] = int(sum(row[str(yr)] > 0 for yr in YEARS))
            sp.append(row)
        sp.append({"period": lab, "rule": "swaps", **{str(yr): int((mk0 & (sw.year == yr).values).sum()) for yr in YEARS}})
    tsp = pd.DataFrame(sp)
    R.table("t1c_rank_corr_by_season_and_period", "Rank correlation by season, before and after June 1", tsp, floatfmt=".2f")
    KEY["rank_corr_by_season_and_period"] = [{k: (None if isinstance(v, float) and pd.isna(v) else (round(float(v), 3) if isinstance(v, (float, np.floating)) else v))
                                              for k, v in r.items()} for r in sp]
    KEY["swaps_by_slice"] = {f"{r['slice']} | {r['rule']}": {"n": int(r["scored for direction"]), "dir": round(r["direction right"], 3),
                                                            "rho": None if pd.isna(r["rank corr"]) else round(r["rank corr"], 3)}
                             for _, r in t.iterrows()}


def swaps_grid_and_loso(sw, pin, pout, R: Report):
    R.section("1d. Fitting the pace weight: five seasons in, one season out")
    y = sw.y.values
    cand = {}
    for fl, (fb, fp) in FULL_GRID.items():
        for w in W_GRID:
            cand[(w, fl)] = delta(pin, pout, wmax=w, full_bat=fb, full_pit=fp)
    # pooled grid
    g = pd.DataFrame([{"full sample": fl, "pace weight max": w, "rank corr": spearman(e, y), "direction right": dir_acc(e, y)}
                      for (w, fl), e in cand.items()])
    gr = g.pivot(index="pace weight max", columns="full sample", values="rank corr")[list(FULL_GRID)].reset_index()
    gd = g.pivot(index="pace weight max", columns="full sample", values="direction right")[list(FULL_GRID)].reset_index()
    R.table("t1d_grid_rank_corr", "Rank correlation over the grid of PACE_WEIGHT_MAX and PACE_FULL_SAMPLE (all six seasons)", gr)
    R.table("t1d_grid_direction", "Direction right over the same grid", gd)
    best = g.loc[g["rank corr"].idxmax()]
    KEY["grid_best_pooled"] = {"wmax": float(best["pace weight max"]), "full": best["full sample"], "rho": round(best["rank corr"], 3)}
    KEY["grid_shipped_ramp"] = {str(w): {"rho": round(spearman(cand[(w, "100 / 30 (shipped)")], y), 3),
                                         "dir": round(dir_acc(cand[(w, "100 / 30 (shipped)")], y), 3)} for w in W_GRID}

    # interval on the gain from raising the weight, shipped ramp
    bt = Boot(y, sw.cluster.values, B_POOLED, seed=13)
    ref = cand[(SHIPPED_W, "100 / 30 (shipped)")]
    rows = []
    for w in (0.0, 0.3, 0.7, 0.8, 1.0):
        rows.append({"pace weight max": w, "compared with": SHIPPED_W, **bt.diff(cand[(w, "100 / 30 (shipped)")], ref)})
    R.table("t1d_weight_vs_shipped", "Other weights against the shipped 0.5 (ramp of 100 PA / 30 IP, paired)", pd.DataFrame(rows))
    KEY["weight_vs_shipped"] = {str(r["pace weight max"]): {"rho_diff": round(r["corr diff"], 3), "rho_ci": [round(r["corr diff lo"], 3), round(r["corr diff hi"], 3)],
                                                             "p_rho_higher": round(r["P(corr higher)"], 3),
                                                             "dir_diff": round(r["direction diff"], 3), "dir_ci": [round(r["dir diff lo"], 3), round(r["dir diff hi"], 3)],
                                                             "p_dir_higher": round(r["P(direction higher)"], 3)} for r in rows}

    # hitters' and pitchers' ramps varied separately
    rows = []
    for fb in (50.0, 100.0, 200.0):
        row = {"hitters: PA for full weight": fb}
        for fp in (15.0, 30.0, 60.0, 120.0):
            row[f"pitchers: {fp:.0f} IP"] = spearman(delta(pin, pout, wmax=0.75, full_bat=fb, full_pit=fp), y)
        rows.append(row)
    R.table("t1d_ramp_by_side", "Rank correlation with the two ramps varied separately (pace weight max 0.75)", pd.DataFrame(rows))
    KEY["ramp_by_side_at_075"] = rows

    # leave one season out
    rows = []
    ship_key = (SHIPPED_W, "100 / 30 (shipped)")
    for held in YEARS:
        tr, te = (sw.year != held).values, (sw.year == held).values
        by_rho = max(cand, key=lambda k: spearman(cand[k][tr], y[tr]))
        by_dir = max(cand, key=lambda k: (dir_acc(cand[k][tr], y[tr]), spearman(cand[k][tr], y[tr])))
        ramp_only = max([k for k in cand if k[1] == "100 / 30 (shipped)"], key=lambda k: spearman(cand[k][tr], y[tr]))
        rows.append({"held-out season": held, "swaps": int(te.sum()),
                     "weight chosen on the other five": by_rho[0], "full sample chosen": by_rho[1],
                     "held-out direction": dir_acc(cand[by_rho][te], y[te]), "held-out rank corr": spearman(cand[by_rho][te], y[te]),
                     "weight chosen (ramp fixed at 100 / 30)": ramp_only[0],
                     "held-out rank corr (ramp fixed)": spearman(cand[ramp_only][te], y[te]),
                     "held-out direction (ramp fixed)": dir_acc(cand[ramp_only][te], y[te]),
                     "chosen for direction": f"{by_dir[0]} / {by_dir[1]}",
                     "held-out direction (chosen for direction)": dir_acc(cand[by_dir][te], y[te]),
                     "shipped: direction": dir_acc(cand[ship_key][te], y[te]), "shipped: rank corr": spearman(cand[ship_key][te], y[te]),
                     "projection only: rank corr": spearman(cand[(0.0, "100 / 30 (shipped)")][te], y[te]),
                     "base rate": dir_acc(np.ones(te.sum()), y[te])})
    t = pd.DataFrame(rows)
    n = t.swaps.values
    avg = {"held-out season": "weighted mean", "swaps": int(n.sum()), "weight chosen on the other five": np.nan,
           "full sample chosen": "", "weight chosen (ramp fixed at 100 / 30)": np.nan, "chosen for direction": ""}
    for c in t.columns:
        if c not in avg:
            avg[c] = float(np.average(t[c].values.astype(float), weights=n))
    t = pd.concat([t, pd.DataFrame([avg])], ignore_index=True)
    R.table("t1d_leave_one_season_out", "Weight fitted on five seasons, scored on the sixth", t)
    KEY["loso_pace_weight"] = {str(r["held-out season"]): {
        "w": None if pd.isna(r["weight chosen on the other five"]) else float(r["weight chosen on the other five"]),
        "full": r["full sample chosen"], "dir": round(r["held-out direction"], 3), "rho": round(r["held-out rank corr"], 3),
        "w_ramp_fixed": None if pd.isna(r["weight chosen (ramp fixed at 100 / 30)"]) else float(r["weight chosen (ramp fixed at 100 / 30)"]),
        "rho_ramp_fixed": round(r["held-out rank corr (ramp fixed)"], 3), "dir_ramp_fixed": round(r["held-out direction (ramp fixed)"], 3),
        "shipped_dir": round(r["shipped: direction"], 3), "shipped_rho": round(r["shipped: rank corr"], 3),
        "base": round(r["base rate"], 3)} for _, r in t.iterrows()}

    # separate weights for hitters and pitchers
    rows = []
    same = (sw.in_side == sw.out_side).values
    for side in ("batting", "pitching"):
        mk = same & (sw.in_side == side).values
        for w in W_GRID:
            e = cand[(w, "100 / 30 (shipped)")][mk]
            rows.append({"swaps": "hitters" if side == "batting" else "pitchers", "n": int(mk.sum()), "pace weight max": w,
                         "rank corr": spearman(e, y[mk]), "direction right": dir_acc(e, y[mk])})
    hp = pd.DataFrame(rows)
    wide = hp.pivot(index="pace weight max", columns="swaps", values=["rank corr", "direction right"])
    wide.columns = [f"{a}, {b}" for a, b in wide.columns]
    R.table("t1d_weight_by_side", "The same weight grid for hitter swaps and pitcher swaps (ramp 100 PA / 30 IP)", wide.reset_index())
    KEY["weight_by_side"] = {s: {str(r["pace weight max"]): {"rho": round(r["rank corr"], 3), "dir": round(r["direction right"], 3)}
                                 for _, r in hp[hp.swaps == s].iterrows()} for s in ("hitters", "pitchers")}

    # a flat lean toward the add
    rows = []
    for lab, k in [("projection only", (0.0, "100 / 30 (shipped)")), ("shipped blend", ship_key), ("pace up to 1.0", (1.0, "100 / 30 (shipped)"))]:
        res = []
        for held in YEARS:
            tr, te = (sw.year != held).values, (sw.year == held).values
            cs = np.arange(0, 3.01, 0.25)
            c = max(cs, key=lambda c: dir_acc(cand[k][tr] + c, y[tr]))
            res.append((held, c, dir_acc(cand[k][te] + c, y[te]), dir_acc(np.ones(te.sum()), y[te]), int((np.abs(y[te]) >= THR).sum())))
        w = np.array([r[4] for r in res], float)
        rows.append({"rule": lab, "lean chosen by fold (SGP)": ", ".join(f"{r[1]:.2f}" for r in res),
                     "held-out direction with lean": float(np.average([r[2] for r in res], weights=w)),
                     "held-out base rate": float(np.average([r[3] for r in res], weights=w)),
                     "seasons beating the base rate": int(sum(r[2] > r[3] for r in res))})
    R.table("t1d_flat_lean", "Adding a constant lean toward the add (fitted on five seasons, scored on the sixth)", pd.DataFrame(rows))
    KEY["flat_lean"] = {r["rule"]: {"dir": round(r["held-out direction with lean"], 3), "base": round(r["held-out base rate"], 3),
                                    "seasons_beating": r["seasons beating the base rate"]} for r in rows}
    return cand


def pickup_ranking(pdt: ft.Panel, R: Report):
    R.section("1d-2. The same weight used to rank single pickups")
    df = pdt.df
    ok = (df.rem >= 0.05).values & (df.elapsed > 0).values
    rem = df.rem.values
    add = (df.action == "Add").values
    early = df.month.isin(["Mar-Apr", "May"]).values
    ws = (0.0, 0.25, 0.5, 0.75, 1.0)
    est = {w: ft.blend_est(pdt, wmax=w) for w in ws}
    real = pdt.m["real"].sum(1)
    rows = []
    for lab, mk in [("Added players", ok & add), ("Added hitters", ok & add & (df.side == "batting").values),
                    ("Added pitchers", ok & add & (df.side == "pitching").values),
                    ("Added before June 1", ok & add & early), ("Added June 1 on", ok & add & ~early),
                    ("Dropped players", ok & ~add)]:
        row = {"sample": lab, "player-dates": int(mk.sum())}
        for w in ws:
            row[f"pace max {w}"] = spearman(est[w][mk] / rem[mk], real[mk] / rem[mk])
        rows.append(row)
    # ranking the adds made on the same day against each other (what a pickup list does)
    A = df[ok & add]
    row = {"sample": "Adds ranked within the same day (days with 6+ adds)", "player-dates": 0}
    for w in ws:
        num = den = 0.0
        n = 0
        for _, g in A.groupby(["year", "date"]):
            if len(g) < 6:
                continue
            r = spearman(est[w][g.index.values], real[g.index.values])
            if not np.isnan(r):
                num += r * len(g)
                den += len(g)
                n += len(g)
        row[f"pace max {w}"] = num / den
        row["player-dates"] = n
    rows.append(row)
    t = pd.DataFrame(rows)
    R.table("t1d_pickup_ranking_by_weight", "Rank correlation of the blended estimate with the result, single players", t,
            note="Estimates and results per day of season left, so the calendar creates no correlation. Ramp 100 PA / 30 IP.")
    KEY["pickup_ranking_by_weight"] = {r["sample"]: {k: round(float(v), 3) for k, v in r.items() if k.startswith("pace")} for r in rows}


def verdicts(sw, rules: dict, R: Report):
    R.section("1e. How far to trust a gain or a loss verdict")
    y = sw.y.values
    m = np.abs(y) >= THR
    rows = []
    ship = [k for k in rules if k.startswith("Shipped")][0]
    sets = cluster_sets(sw.cluster.values, B_CELL, seed=17)
    right = "verdict was right (for 'no call': add was better)"
    for lab, k in [("projection only", "Projection only (stand-in)"), ("shipped blend", ship),
                   ("pace up to 1.0", "Pace up to 1.0 at 100 PA / 30 IP"), ("pace only", "Current pace only")]:
        e = rules[k]
        for band, mk, truth in [("says gain (estimate at least +0.3)", e >= 0.3, y > 0), ("says loss (estimate at most -0.3)", e <= -0.3, y < 0),
                                ("no call (within 0.3)", np.abs(e) < 0.3, y > 0)]:
            mm = mk & m
            bs = [truth[i][mm[i]].mean() if mm[i].any() else np.nan for i in sets]
            rows.append({"rule": lab, "verdict": band, "swaps": int(mm.sum()),
                         right: float(truth[mm].mean()) if mm.any() else np.nan,
                         "lo": np.nanpercentile(bs, 5), "hi": np.nanpercentile(bs, 95),
                         "base rate for that outcome": float((y[m] > 0).mean()) if "loss" not in band else float((y[m] < 0).mean())})
    t = pd.DataFrame(rows)
    R.table("t1e_verdict_reliability", "When the rule calls a gain or a loss, how often it was one", t)
    KEY["verdicts"] = {f"{r['rule']} | {r['verdict']}": {"n": int(r["swaps"]), "right": round(r[right], 3), "ci": [round(r["lo"], 3), round(r["hi"], 3)],
                                                        "base": round(r["base rate for that outcome"], 3)} for _, r in t.iterrows()}

    # the three figures move_value.py quotes beside the verdict, season by season
    def three(e, yy, clusters, B, seed):
        mm = np.abs(yy) >= THR
        g, l = (e >= 0.3) & mm, (e <= -0.3) & mm
        ss = cluster_sets(clusters, B, seed)
        def ci(mask, truth):
            bs = [truth[i][mask[i]].mean() if mask[i].any() else np.nan for i in ss]
            return np.nanpercentile(bs, 5), np.nanpercentile(bs, 95)
        b_lo, b_hi = ci(mm, yy > 0)
        g_lo, g_hi = ci(g, yy > 0)
        l_lo, l_hi = ci(l, yy < 0)
        return {"swaps of 0.25+ SGP": int(mm.sum()), "base rate (add was better)": float((yy[mm] > 0).mean()), "base lo": b_lo, "base hi": b_hi,
                "positive readings": int(g.sum()), "positive reading right": float((yy[g] > 0).mean()) if g.any() else np.nan, "pos lo": g_lo, "pos hi": g_hi,
                "negative readings": int(l.sum()), "negative reading right": float((yy[l] < 0).mean()) if l.any() else np.nan, "neg lo": l_lo, "neg hi": l_hi}
    for nm, k in [("shipped", ship), ("pace_075", "Pace up to 0.75 at 100 PA / 30 IP")]:
        rows = []
        for lab, mk in [(str(yr), (sw.year == yr).values) for yr in YEARS] + [("all six", np.ones(len(sw), bool)), ("2021 to 2025", (sw.year <= 2025).values)]:
            rows.append({"season": lab, **three(rules[k][mk], y[mk], sw.cluster.values[mk], B_CELL, 17)})
        t3 = pd.DataFrame(rows)
        title = ("The three figures quoted beside the verdict, by season: " +
                 ("shipped blend (pace up to 0.5)" if nm == "shipped" else "pace up to 0.75"))
        R.table(f"t1e_three_figures_by_season_{nm}", title, t3,
                note="A positive reading is an estimate of +0.3 SGP or more, a negative one -0.3 or less; both are scored on swaps "
                     "whose result was at least 0.25 SGP either way. Projection: the stand-in.")
        KEY[f"three_figures_by_season_{nm}"] = {r["season"]: {
            "n": int(r["swaps of 0.25+ SGP"]), "base": round(r["base rate (add was better)"], 3), "base_ci": [round(r["base lo"], 3), round(r["base hi"], 3)],
            "pos_n": int(r["positive readings"]), "pos_right": round(r["positive reading right"], 3), "pos_ci": [round(r["pos lo"], 3), round(r["pos hi"], 3)],
            "neg_n": int(r["negative readings"]), "neg_right": round(r["negative reading right"], 3), "neg_ci": [round(r["neg lo"], 3), round(r["neg hi"], 3)]}
            for _, r in t3.iterrows()}


def usage_variant(sw, pin, pout, R: Report):
    R.section("1f. Playing time and role from recent usage, rates from the projection")
    y = sw.y.values
    bt = Boot(y, sw.cluster.values, B_POOLED, seed=19)
    ship = delta(pin, pout, wmax=SHIPPED_W)
    proj = delta(pin, pout, wmax=0.0)
    names = {"pace": "Season-to-date pace (the shipped source)",
             "ratey": "Season-to-date rates on projected playing time",
             "voly": "Projection's rates on season-to-date playing time and saves",
             "use14": "Projection's rates on last-14-day playing time and saves",
             "use21": "Projection's rates on last-21-day playing time and saves",
             "use30": "Projection's rates on last-30-day playing time and saves",
             "usey14": "Season-to-date rates on last-14-day playing time and saves",
             "usey30": "Season-to-date rates on last-30-day playing time and saves"}
    rows, store = [], {}
    for src, lab in names.items():
        for w in (0.5, 1.0):
            e = delta(pin, pout, wmax=w, source=src)
            store[(src, w)] = e
            d = bt.diff(e, proj)
            rows.append({"what replaces pace in the blend": lab, "weight max (ramp 100 PA / 30 IP)": w, **bt.row(e),
                         "corr gain over projection only": d["corr diff"], "gain lo": d["corr diff lo"], "gain hi": d["corr diff hi"]})
    t = pd.DataFrame(rows).drop(columns=["swaps"])
    R.table("t1f_usage_variants_pooled", f"Which part of pace helps: {len(sw)} swaps, all seasons", t)
    KEY["usage_variants"] = {f"{r['what replaces pace in the blend']} | w={r['weight max (ramp 100 PA / 30 IP)']}":
                             {"dir": round(r["direction right"], 3), "rho": round(r["rank corr"], 3),
                              "rho_ci": [round(r["corr lo"], 3), round(r["corr hi"], 3)],
                              "gain_over_proj": round(r["corr gain over projection only"], 3),
                              "gain_ci": [round(r["gain lo"], 3), round(r["gain hi"], 3)]} for _, r in t.iterrows()}

    # hitters / pitchers / early / late
    rows = []
    bat = (sw.in_side == "batting").values
    early = sw.month.isin(["Mar-Apr", "May"]).values
    for lab, mk in [("Hitter swaps", bat), ("Pitcher swaps", ~bat), ("Before June 1", early), ("June 1 on", ~early)]:
        row = {"slice": lab, "swaps": int(mk.sum()), "projection only": spearman(proj[mk], y[mk])}
        for src in names:
            row[src + " (w 1.0)"] = spearman(store[(src, 1.0)][mk], y[mk])
        rows.append(row)
        row = {"slice": lab + ", direction right", "swaps": int((mk & (np.abs(y) >= THR)).sum()), "projection only": dir_acc(proj[mk], y[mk])}
        for src in names:
            row[src + " (w 1.0)"] = dir_acc(store[(src, 1.0)][mk], y[mk])
        rows.append(row)
    t2 = pd.DataFrame(rows)
    R.table("t1f_usage_variants_by_slice", "Rank correlation (and direction) by slice, weight max 1.0", t2,
            note="Columns: pace = shipped source; ratey = season-to-date rates only; voly = season-to-date playing "
                 "time and saves only; use14/21/30 = the projection's rates on the last 14, 21 or 30 days of playing "
                 "time and saves; usey14/30 = season-to-date rates on that recent playing time.")
    KEY["usage_by_slice"] = {r["slice"]: {k: round(float(v), 3) for k, v in r.items() if k not in ("slice", "swaps")} for _, r in t2.iterrows()}

    # leave one season out over (source, weight)
    cand = {(src, w): delta(pin, pout, wmax=w, source=src) for src in names for w in W_GRID}
    rows = []
    for held in YEARS:
        tr, te = (sw.year != held).values, (sw.year == held).values
        best_use = max([k for k in cand if k[0] in ("use14", "use21", "use30", "voly")], key=lambda k: spearman(cand[k][tr], y[tr]))
        best_any = max(cand, key=lambda k: spearman(cand[k][tr], y[tr]))
        best_pace = max([k for k in cand if k[0] == "pace"], key=lambda k: spearman(cand[k][tr], y[tr]))
        rows.append({"held-out season": held, "swaps": int(te.sum()),
                     "best usage rule on the other five": f"{best_use[0]} w={best_use[1]}",
                     "usage rule, held-out rank corr": spearman(cand[best_use][te], y[te]),
                     "usage rule, held-out direction": dir_acc(cand[best_use][te], y[te]),
                     "best pace rule on the other five": f"w={best_pace[1]}",
                     "pace rule, held-out rank corr": spearman(cand[best_pace][te], y[te]),
                     "pace rule, held-out direction": dir_acc(cand[best_pace][te], y[te]),
                     "best of any source": f"{best_any[0]} w={best_any[1]}"})
    t3 = pd.DataFrame(rows)
    n = t3.swaps.values
    avg = {c: (float(np.average(t3[c].values.astype(float), weights=n)) if t3[c].dtype != object and c not in ("held-out season", "swaps") else "")
           for c in t3.columns}
    avg["held-out season"], avg["swaps"] = "weighted mean", int(n.sum())
    t3 = pd.concat([t3, pd.DataFrame([avg])], ignore_index=True)
    R.table("t1f_usage_leave_one_season_out", "Usage rules against pace rules, fitted on five seasons and scored on the sixth", t3)
    KEY["usage_loso"] = {str(r["held-out season"]): {"usage_rho": round(float(r["usage rule, held-out rank corr"]), 3),
                                                     "pace_rho": round(float(r["pace rule, held-out rank corr"]), 3),
                                                     "usage_dir": round(float(r["usage rule, held-out direction"]), 3),
                                                     "pace_dir": round(float(r["pace rule, held-out direction"]), 3),
                                                     "best_any": r["best of any source"]} for _, r in t3.iterrows()}


def bridge_2026(sw, pin, pout, R: Report):
    R.section("1g. The 2026 bridge: stand-in projection against the tool's real one, same swaps")
    p = dl.ME_DIR / "audit" / "2026" / "decisions" / "swap_rule" / "swap_features.csv"
    if not p.exists():
        return
    a = pd.read_csv(p)
    a["date"] = pd.to_datetime(a["date"]).dt.date
    s = sw.reset_index().rename(columns={"index": "row"})
    j = s[s.year == 2026].merge(a, on=["date", "team", "player_in", "player_out"], how="inner", suffixes=("", "_audit"))
    j = j.dropna(subset=["est_ros_in", "est_ros_out"])
    idx = j.row.values
    y = sw.y.values[idx]
    pi, po = pin.take(idx), pout.take(idx)
    rows = []
    for w in (0.0, 0.25, 0.5, 0.75, 1.0):
        wi, wo = ft.pace_w(pi, w, *SHIPPED_FULL), ft.pace_w(po, w, *SHIPPED_FULL)
        pace_i, pace_o = pi.m["pace"].sum(1), po.m["pace"].sum(1)
        real = ((1 - wi) * j.est_ros_in.values + wi * pace_i) - ((1 - wo) * j.est_ros_out.values + wo * pace_o)
        stand = delta(pi, po, wmax=w)
        rows.append({"pace weight max": w, "swaps": len(j), "scored": int((np.abs(y) >= THR).sum()),
                     "tool's projection: direction": dir_acc(real, y), "tool's projection: rank corr": spearman(real, y),
                     "stand-in: direction": dir_acc(stand, y), "stand-in: rank corr": spearman(stand, y)})
    t = pd.DataFrame(rows)
    R.table("t1g_bridge_2026", "2026 swaps scored with the tool's own rest-of-season projection and with the stand-in", t,
            note="The tool's projection is the audit's reconstruction (Steamer rest-of-season files saved on April 27 "
                 "and July 3). Pace, the ramp and the realized result are this backtest's. "
                 f"Rank correlation between the two projections' swap estimates: "
                 f"{spearman(delta(pi, po, wmax=0.0), (j.est_ros_in - j.est_ros_out).values):.2f}. "
                 f"Base rate on these swaps: {dir_acc(np.ones(len(y)), y):.3f}.")
    KEY["bridge_2026"] = {str(r["pace weight max"]): {"tool_dir": round(r["tool's projection: direction"], 3), "tool_rho": round(r["tool's projection: rank corr"], 3),
                                                      "standin_dir": round(r["stand-in: direction"], 3), "standin_rho": round(r["stand-in: rank corr"], 3)}
                          for _, r in t.iterrows()}
    KEY["bridge_2026"]["n"] = int(len(j))
    KEY["bridge_2026"]["base_rate"] = round(dir_acc(np.ones(len(y)), y), 3)
    KEY["bridge_2026"]["proj_agreement_rho"] = round(spearman(delta(pi, po, wmax=0.0), (j.est_ros_in - j.est_ros_out).values), 3)
    KEY["bridge_2026"]["audit_base_rate_same_swaps"] = round(dir_acc(np.ones(len(j)), j.realized_delta.values), 3)

    # the three figures move_value.py quotes for 2026, step by step from the audit's scoring to this one
    jj = j.dropna(subset=["ytd_pace_in", "ytd_pace_out", "realized_delta"])
    ix = jj.row.values
    y_mine, y_audit = sw.y.values[ix], jj.realized_delta.values
    pi2, po2 = pin.take(ix), pout.take(ix)
    flat_audit = 0.5 * (jj.est_ros_in.values + jj.ytd_pace_in.values) - 0.5 * (jj.est_ros_out.values + jj.ytd_pace_out.values)
    wi, wo = ft.pace_w(pi2, SHIPPED_W, *SHIPPED_FULL), ft.pace_w(po2, SHIPPED_W, *SHIPPED_FULL)
    ramp_tool = ((1 - wi) * jj.est_ros_in.values + wi * pi2.m["pace"].sum(1)) - ((1 - wo) * jj.est_ros_out.values + wo * po2.m["pace"].sum(1))
    standin = delta(pi2, po2, wmax=SHIPPED_W)

    def three(e, yy):
        mm = np.abs(yy) >= THR
        g, l = (e >= 0.3) & mm, (e <= -0.3) & mm
        return {"swaps of 0.25+ SGP": int(mm.sum()), "base rate": float((yy[mm] > 0).mean()),
                "positive readings": int(g.sum()), "positive reading right": float((yy[g] > 0).mean()),
                "negative readings": int(l.sum()), "negative reading right": float((yy[l] < 0).mean())}
    rec = pd.DataFrame([
        {"estimate": "Audit's saved estimates, flat 50/50 blend", "result scored by": "the audit (October denominators, its player matches)", **three(flat_audit, y_audit)},
        {"estimate": "Audit's saved estimates, flat 50/50 blend", "result scored by": "this backtest (rebuilt denominators, corrected matches)", **three(flat_audit, y_mine)},
        {"estimate": "Tool's projection with this backtest's pace and the shipped ramp", "result scored by": "this backtest", **three(ramp_tool, y_mine)},
        {"estimate": "Stand-in projection, shipped blend", "result scored by": "this backtest", **three(standin, y_mine)}])
    R.table("t1g_three_figures_2026", "2026: the three figures quoted beside the verdict, from the audit's scoring to this backtest's", rec,
            note=f"{len(jj)} swaps from 2026 with every input present. The audit's estimates are in SGP at the October denominators.")
    KEY["three_figures_2026_reconciliation"] = [{k: (round(float(v), 3) if isinstance(v, (float, np.floating)) else v) for k, v in r.items()} for r in rec.to_dict("records")]


# ---------------------------------------------------------------------------
# 2. Pace weight by category
# ---------------------------------------------------------------------------
def category_swaps(sw, pin, pout, R: Report):
    R.section("2a. Pace by category, measured on swaps (added minus dropped, per category)")
    rows = []
    early_all = sw.month.isin(["Mar-Apr", "May"]).values
    same = (sw.in_side == sw.out_side).values
    grids = {w: (ft.blend_cats(pin, wmax=w) - ft.blend_cats(pout, wmax=w)) for w in W_GRID}
    real = pin.m["real"] - pout.m["real"]
    for side in ("batting", "pitching"):
        base = same & (sw.in_side == side).values
        for j, c in enumerate(ft.CATS[side]):
            for lab, mk in [("all year", base), ("before June 1", base & early_all), ("June 1 on", base & ~early_all)]:
                yc = real[mk, j]
                rho = {w: spearman(grids[w][mk, j], yc) for w in W_GRID}
                bw = max(W_GRID, key=lambda w: rho[w])
                bt = Boot(yc, sw.cluster.values[mk], B_CELL, seed=23)
                _, r0 = bt.dist(grids[0.0][mk, j])
                _, r5 = bt.dist(grids[0.5][mk, j])
                _, r1 = bt.dist(grids[1.0][mk, j])
                # weight fitted on five seasons, scored on the sixth
                held_gain, held_w = [], []
                for held in YEARS:
                    tr, te = mk & (sw.year != held).values, mk & (sw.year == held).values
                    if te.sum() < 8:
                        continue
                    w_tr = max(W_GRID, key=lambda w: spearman(grids[w][tr, j], real[tr, j]))
                    held_w.append(w_tr)
                    held_gain.append((te.sum(), spearman(grids[w_tr][te, j], real[te, j]) - spearman(grids[0.0][te, j], real[te, j])))
                hg = np.average([g for _, g in held_gain], weights=[n for n, _ in held_gain]) if held_gain else np.nan
                rows.append({"category": c.upper(), "period": lab, "swaps": int(mk.sum()),
                             "mean abs realized diff (SGP)": float(np.abs(yc).mean()),
                             "corr, projection only": rho[0.0], "corr, pace max 0.5": rho[0.5], "corr, pace max 1.0": rho[1.0],
                             "best weight": bw,
                             "gain at 1.0 over projection": rho[1.0] - rho[0.0],
                             "gain lo": np.nanpercentile(r1 - r0, 5), "gain hi": np.nanpercentile(r1 - r0, 95),
                             "P(pace helps)": float(np.nanmean(r1 > r0)),
                             "P(1.0 beats 0.5)": float(np.nanmean(r1 > r5)),
                             "weights chosen on five seasons": ", ".join(f"{w:.1f}" for w in held_w),
                             "held-out gain over projection": hg})
    t = pd.DataFrame(rows)
    R.table("t2a_category_swaps", "Rank correlation of the estimated with the realized per-category difference", t,
            note="Ramp fixed at 100 PA / 30 IP. 'Gain' is the correlation at pace weight max 1.0 minus projection only.")
    KEY["category_swaps"] = {f"{r['category']} | {r['period']}": {
        "n": int(r["swaps"]), "rho0": round(r["corr, projection only"], 3), "rho05": round(r["corr, pace max 0.5"], 3),
        "rho1": round(r["corr, pace max 1.0"], 3), "best_w": float(r["best weight"]),
        "gain": round(r["gain at 1.0 over projection"], 3), "gain_ci": [round(r["gain lo"], 3), round(r["gain hi"], 3)],
        "p_helps": round(r["P(pace helps)"], 3), "held_out_gain": None if pd.isna(r["held-out gain over projection"]) else round(r["held-out gain over projection"], 3)}
        for _, r in t.iterrows()}
    return t


def category_players(pdt: ft.Panel, R: Report):
    R.section("2b. Pace by category, measured on single players, by month")
    df = pdt.df
    ok = (df.rem >= 0.05).values & (df.elapsed > 0).values
    rem = df.rem.values
    clusters = (df.year.astype(str) + "|" + df.team).values
    w_ship = {w: ft.pace_w(pdt, w, *SHIPPED_FULL) for w in W_GRID}
    rows = []
    for side in ("batting", "pitching"):
        sm = ok & (df.side == side).values
        for j, c in enumerate(ft.CATS[side]):
            for mo in MONTHS:
                mk = sm & (df.month == mo).values
                if mk.sum() < 40:
                    continue
                yc = pdt.m["real"][mk, j] / rem[mk]
                pr, pc = pdt.m["proj"][mk, j] / rem[mk], pdt.m["pace"][mk, j] / rem[mk]
                est = {w: (1 - w_ship[w][mk]) * pr + w_ship[w][mk] * pc for w in W_GRID}
                rho = {w: spearman(est[w], yc) for w in W_GRID}
                bw = max(W_GRID, key=lambda w: rho[w])
                bt = Boot(yc, clusters[mk], 600, seed=29)
                _, r0 = bt.dist(est[0.0])
                _, r1 = bt.dist(est[1.0])
                _, r5 = bt.dist(est[0.5])
                rows.append({"category": c.upper(), "month": mo, "player-dates": int(mk.sum()),
                             "median PA or IP to date": float(np.median(df["sample"].values[mk])),
                             "corr, projection only": rho[0.0], "corr, pace max 0.5": rho[0.5], "corr, pace max 1.0": rho[1.0],
                             "best weight": bw, "gain at 1.0": rho[1.0] - rho[0.0],
                             "gain lo": np.nanpercentile(r1 - r0, 5), "gain hi": np.nanpercentile(r1 - r0, 95),
                             "P(pace helps)": float(np.nanmean(r1 > r0)), "P(1.0 beats 0.5)": float(np.nanmean(r1 > r5))})
    t = pd.DataFrame(rows)
    R.table("t2b_category_players_by_month", "Each added or dropped player's rest-of-season category output, per day left", t,
            note="Every Add and Drop row with at least 5% of the season left, after Opening Day. Estimates and results "
                 "are divided by the share of season left, so the calendar does not create correlation. Ramp 100 PA / 30 IP.")
    wide = t.pivot(index="category", columns="month", values="best weight").reindex(
        [c.upper() for c in dl.ALL_CATS])[[m for m in MONTHS if m in t.month.unique()]].reset_index()
    R.table("t2b_best_weight_by_month", "Best pace weight max by category and month (single players)", wide, floatfmt=".1f")
    gain = t.pivot(index="category", columns="month", values="gain at 1.0").reindex(
        [c.upper() for c in dl.ALL_CATS])[[m for m in MONTHS if m in t.month.unique()]].reset_index()
    R.table("t2b_gain_by_month", "Gain in rank correlation from pace (weight max 1.0 minus projection only)", gain)
    ph = t.pivot(index="category", columns="month", values="P(pace helps)").reindex(
        [c.upper() for c in dl.ALL_CATS])[[m for m in MONTHS if m in t.month.unique()]].reset_index()
    R.table("t2b_p_helps_by_month", "Share of bootstrap resamples in which pace helped", ph, floatfmt=".2f")
    KEY["category_players"] = {f"{r['category']} | {r['month']}": {"n": int(r["player-dates"]), "rho0": round(r["corr, projection only"], 3),
                                                                  "rho1": round(r["corr, pace max 1.0"], 3), "best_w": float(r["best weight"]),
                                                                  "gain": round(r["gain at 1.0"], 3), "gain_ci": [round(r["gain lo"], 3), round(r["gain hi"], 3)],
                                                                  "p_helps": round(r["P(pace helps)"], 3)} for _, r in t.iterrows()}

    # which part of pace: rates or playing time, per category
    rows = []
    early = df.month.isin(["Mar-Apr", "May"]).values
    for side in ("batting", "pitching"):
        sm = ok & (df.side == side).values
        for j, c in enumerate(ft.CATS[side]):
            for lab, mk in [("before June 1", sm & early), ("June 1 on", sm & ~early)]:
                yc = pdt.m["real"][mk, j] / rem[mk]
                row = {"category": c.upper(), "period": lab, "player-dates": int(mk.sum()),
                       "projection": spearman(pdt.m["proj"][mk, j] / rem[mk], yc)}
                for src, nm in [("pace", "pace (rates and playing time)"), ("ratey", "season-to-date rates only"),
                                ("voly", "season-to-date playing time only"), ("use30", "last 30 days of playing time")]:
                    row[nm] = spearman(pdt.m[src][mk, j] / rem[mk], yc)
                rows.append(row)
    t2 = pd.DataFrame(rows)
    R.table("t2b_category_sources", "Rank correlation with the result of each raw source, unblended", t2,
            note="For saves, 'playing time only' carries the save pace (role) and 'rates only' carries the projection's saves.")
    KEY["category_sources"] = {f"{r['category']} | {r['period']}": {k: round(float(v), 3) for k, v in r.items() if k not in ("category", "period", "player-dates")}
                               for _, r in t2.iterrows()}
    return t


def category_designs(sw, pin, pout, R: Report):
    R.section("2c. Does a per-category pace weight improve the swap verdict?")
    y = sw.y.values
    bt = Boot(y, sw.cluster.values, B_POOLED, seed=31)

    def est(wmax, cat_w):
        return ft.blend_est(pin, wmax=wmax, cat_w=cat_w) - ft.blend_est(pout, wmax=wmax, cat_w=cat_w)

    off = lambda *cs: {c: 0.0 for c in cs}  # noqa: E731
    designs = {
        f"Shipped: {SHIPPED_W} on all ten": (SHIPPED_W, None),
        "1.0 on all ten": (1.0, None),
        "1.0, none on AVG": (1.0, off("avg")),
        "1.0, none on AVG, HR, W, K": (1.0, off("avg", "hr", "w", "k")),
        "1.0 on ERA, WHIP, SV, SB, R only": (1.0, off("avg", "hr", "rbi", "w", "k")),
        "0.5, none on AVG": (0.5, off("avg")),
        "1.0 for hitters' counting stats, 0.5 for pitchers, none on AVG": (1.0, {"avg": 0.0, "era": 0.5, "whip": 0.5, "w": 0.5, "k": 0.5, "sv": 0.5}),
    }
    ests = {k: est(*v) for k, v in designs.items()}
    # per-category weights fitted on five seasons (grid 0, 0.5, 1 per category), scored on the sixth
    real = pin.m["real"] - pout.m["real"]
    same = (sw.in_side == sw.out_side).values
    grids = {w: (ft.blend_cats(pin, wmax=w) - ft.blend_cats(pout, wmax=w)) for w in (0.0, 0.5, 1.0)}
    loso = np.zeros(len(sw))
    chosen = []
    for held in YEARS:
        tr, te = (sw.year != held).values, (sw.year == held).values
        cw = {}
        for side in ("batting", "pitching"):
            base = same & tr & (sw.in_side == side).values
            for j, c in enumerate(ft.CATS[side]):
                cw[c] = max((0.0, 0.5, 1.0), key=lambda w: spearman(grids[w][base, j], real[base, j]))
        chosen.append({"held-out season": held, **{c.upper(): cw[c] for c in dl.ALL_CATS}})
        loso[te] = est(1.0, cw)[te]
    ests["Per-category weights fitted on the other five seasons"] = loso
    ship = ests[f"Shipped: {SHIPPED_W} on all ten"]
    rows = []
    for k, e in ests.items():
        d = bt.diff(e, ship)
        rows.append({"design": k, **bt.row(e), "corr minus shipped": d["corr diff"], "diff lo": d["corr diff lo"], "diff hi": d["corr diff hi"],
                     "P(beats shipped on corr)": d["P(corr higher)"], "P(beats shipped on direction)": d["P(direction higher)"]})
    t = pd.DataFrame(rows).drop(columns=["swaps", "scored for direction"])
    R.table("t2c_category_designs", "Swap verdict under different per-category pace weights", t)
    R.table("t2c_category_weights_by_fold", "Per-category weights chosen on each five-season fold (grid 0, 0.5, 1)", pd.DataFrame(chosen), floatfmt=".1f")
    per = pd.DataFrame([{"season": yr, **{k: spearman(e[(sw.year == yr).values], y[(sw.year == yr).values]) for k, e in ests.items()}} for yr in YEARS])
    R.table("t2c_category_designs_by_season", "Same designs, rank correlation by season", per)
    KEY["category_designs"] = {r["design"]: {"dir": round(r["direction right"], 3), "rho": round(r["rank corr"], 3),
                                             "rho_minus_shipped": round(r["corr minus shipped"], 3),
                                             "ci": [round(r["diff lo"], 3), round(r["diff hi"], 3)],
                                             "p_beats_shipped": round(r["P(beats shipped on corr)"], 3)} for _, r in t.iterrows()}
    KEY["category_weights_by_fold"] = chosen


# ---------------------------------------------------------------------------
# 3. FAAB
# ---------------------------------------------------------------------------
BUCKETS = [(-1, 6, "under 6"), (6, 12, "6 to 12"), (12, 18, "12 to 18"), (18, 60, "18 or more")]


def add_excess(a: pd.DataFrame, yardstick: str = "profile", value: str = "sgp_tenure", weeks: str = "weeks_held") -> np.ndarray:
    """SGP above the average free pickup: the add's SGP minus the free
    ($0) pickups' SGP per roster-week x the weeks he was held.

    The free-pickup rate has to come from somewhere, and the answer moves
    with the choice (see the robustness table):
      profile  rate by side and month of pickup pooled over all seasons,
               scaled to each season's own level for that side (default:
               14 month-by-side rates and 12 season levels from about
               1,000 free pickups)
      cells    a separate rate for every season x side x month (the 2026
               audit's yardstick; about 80 cells, many with under 10
               pickups), falling back to the season's rate for cells with
               fewer than `min_cell` pickups
      cells_all  the same with no minimum
      season   one rate per season and side
    """
    free = a[a.bid == 0]
    fy = free.groupby(["year", "side"])
    season_rate = (fy[value].sum() / fy[weeks].sum()).to_dict()
    if yardstick == "season":
        rate = np.array([season_rate.get((y, s), 0.0) for y, s in zip(a.year, a.side)])
    elif yardstick in ("cells", "cells_all"):
        g = free.groupby(["year", "side", "month"])
        num, den, cnt = g[value].sum(), g[weeks].sum(), g.size()
        need = 5 if yardstick == "cells" else 1
        mrate = {k: num[k] / den[k] for k in num.index if den[k] > 0 and cnt[k] >= need}
        rate = np.array([mrate.get((y, s, m), season_rate.get((y, s), 0.0)) for y, s, m in zip(a.year, a.side, a.month)])
    else:
        mclip = lambda m: min(max(int(m), 4), 9)          # March with April, October with September  # noqa: E731
        fm = free.assign(m2=[mclip(m) for m in free.month]).groupby(["side", "m2"])
        prof = (fm[value].sum() / fm[weeks].sum()).to_dict()
        fs = free.groupby("side")
        side_rate = (fs[value].sum() / fs[weeks].sum()).to_dict()
        rate = np.array([prof.get((s, mclip(m)), side_rate.get(s, 0.0)) * season_rate.get((y, s), side_rate.get(s, 0.0)) / side_rate[s]
                         if side_rate.get(s) else 0.0 for y, s, m in zip(a.year, a.side, a.month)])
    return a[value].values - rate * a[weeks].values


def lam_shipped(w: np.ndarray) -> np.ndarray:
    out = np.zeros(len(w))
    for mn, lam in sorted(SHIPPED_LAMBDA):          # ascending thresholds; later ones overwrite
        out = np.where(w >= mn, lam, out)
    return out


def lam_anchors(w, anchors, floor: float) -> np.ndarray:
    """move_value.sgp_per_unit in its November form: straight lines between
    anchors, flat at the first anchor's value with more weeks left than it,
    flat at the last anchor's value with fewer, never below the floor."""
    w = np.asarray(w, float)
    pts = sorted([tuple(x) for x in anchors])
    xs, ys = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
    return np.maximum(floor, np.interp(w, xs, ys, left=ys[0], right=ys[-1]))


def live_schedule_differs() -> bool:
    """True when move_value.py holds a schedule that is neither pinned version."""
    if "error" in LIVE:
        return False
    sched = [tuple(x) for x in LIVE["LAMBDA_SCHEDULE"]]
    if LIVE["LAMBDA_FLOOR"] is None:
        return sched != SHIPPED_LAMBDA
    return not (sched == NOV_ANCHORS and LIVE["LAMBDA_FLOOR"] == NOV_FLOOR)


def lam_live(w: np.ndarray) -> np.ndarray:
    if LIVE["LAMBDA_FLOOR"] is None:
        out = np.zeros(len(w))
        for mn, lam in sorted([tuple(x) for x in LIVE["LAMBDA_SCHEDULE"]]):
            out = np.where(np.asarray(w, float) >= mn, lam, out)
        return out
    return lam_anchors(w, LIVE["LAMBDA_SCHEDULE"], LIVE["LAMBDA_FLOOR"])


def live_label() -> str:
    pts = ", ".join(f"{lam:g} at {wk:g} weeks" for wk, lam in sorted([tuple(x) for x in LIVE["LAMBDA_SCHEDULE"]], reverse=True))
    return f"move_value.py at run time ({pts}; " + (f"straight lines, floor {LIVE['LAMBDA_FLOOR']:g})" if LIVE["LAMBDA_FLOOR"] is not None else "steps)")


def _hats(w: np.ndarray) -> np.ndarray:
    """Weights of the three anchors (18, 13, 4 weeks) at each w, so that the
    interpolated schedule is hats @ anchor values."""
    w = np.clip(np.asarray(w, float), ANCHOR_WEEKS[2], ANCHOR_WEEKS[0])
    h = np.zeros((len(w), 3))
    hi = w >= ANCHOR_WEEKS[1]
    t = (w - ANCHOR_WEEKS[1]) / (ANCHOR_WEEKS[0] - ANCHOR_WEEKS[1])
    h[hi, 0], h[hi, 1] = t[hi], 1 - t[hi]
    t2 = (w - ANCHOR_WEEKS[2]) / (ANCHOR_WEEKS[1] - ANCHOR_WEEKS[2])
    h[~hi, 1], h[~hi, 2] = t2[~hi], 1 - t2[~hi]
    return h


def fit_schedules(w, u, e) -> dict:
    """Weighted least squares for excess = lambda(weeks) x units, error
    variance proportional to units (so a flat schedule is sum(excess) / sum(units))."""
    out = {}
    out["flat"] = ("flat", [float(e.sum() / u.sum())])
    lv = []
    for mn, mx in [(18, 99), (8, 18), (-1, 8)]:
        m = (w >= mn) & (w < mx)
        lv.append(float(e[m].sum() / u[m].sum()) if u[m].sum() > 0 else 0.0)
    out["step, refit levels"] = ("step", lv)
    out["straight line through zero"] = ("line0", [float((e * w).sum() / (w * w * u).sum())])
    X = np.c_[np.sqrt(u), w * np.sqrt(u)]
    b = np.linalg.lstsq(X, e / np.sqrt(u), rcond=None)[0]
    out["straight line with a floor"] = ("line", [float(b[0]), float(b[1])])
    best = None
    for p in np.arange(0.0, 2.01, 0.05):
        f = w ** p
        a = float((e * f).sum() / (f * f * u).sum())
        loss = float((((e - a * f * u) ** 2) / u).sum())
        if best is None or loss < best[0]:
            best = (loss, a, float(p))
    out["power curve"] = ("power", [best[1], best[2]])
    # the November format: values at 18, 13 and 4 weeks joined by straight lines
    H = _hats(w)
    ru = np.sqrt(u)
    a3 = np.linalg.lstsq(H * ru[:, None], e / ru, rcond=None)[0]
    out["anchors at 18 / 13 / 4 weeks, all three fitted"] = ("anchors", [float(max(0.0, v)) for v in a3])
    a2 = np.linalg.lstsq(H[:, 1:] * ru[:, None], (e - NOV_ANCHORS[0][1] * H[:, 0] * u) / ru, rcond=None)[0]
    out["anchors, first kept at 0.15, later two fitted"] = ("anchors", [NOV_ANCHORS[0][1]] + [float(max(0.0, v)) for v in a2])
    return out


def lam_eval(kind: str, par: list, w: np.ndarray) -> np.ndarray:
    w = np.asarray(w, float)
    if kind == "flat":
        return np.full(len(w), par[0])
    if kind == "step":
        return np.where(w >= 18, par[0], np.where(w >= 8, par[1], par[2]))
    if kind == "line0":
        return par[0] * w
    if kind == "line":
        return np.maximum(0.0, par[0] + par[1] * w)
    if kind == "power":
        return par[0] * w ** par[1]
    if kind == "anchors":
        return lam_anchors(w, list(zip(ANCHOR_WEEKS, par)), 0.0)
    if kind == "shipped":
        return lam_shipped(w)
    if kind == "zero":
        return np.zeros(len(w))
    raise ValueError(kind)


def faab(adds: pd.DataFrame, ctx: ft.Ctx, R: Report):
    R.section("3. FAAB: what a unit bought, by weeks left")
    a = adds.copy().reset_index(drop=True)
    a["excess"] = add_excess(a)
    paid = a[a.bid > 0].copy()
    KEY["faab_counts"] = {"adds_scored": int(len(a)), "paid": int(len(paid)), "units": int(paid.bid.sum()),
                          "free": int((a.bid == 0).sum())}
    fr = a[a.bid == 0].groupby(["year", "side"]).apply(lambda g: g.sgp_tenure.sum() / g.weeks_held.sum(), include_groups=False).unstack().reset_index()
    fr.columns = ["season", "hitters", "pitchers"]
    R.table("t3_free_pickup_rate", "The yardstick: SGP per roster-week from free ($0) pickups, by season", fr)
    f0 = a[a.bid == 0].assign(m2=lambda d: d.month.clip(4, 9))
    fm = f0.groupby(["side", "m2"]).apply(lambda g: pd.Series({"free pickups": len(g), "SGP per roster-week": g.sgp_tenure.sum() / g.weeks_held.sum(),
                                                               "mean weeks held": g.weeks_held.mean()}), include_groups=False).reset_index()
    fm["month of pickup"] = fm.m2.map({4: "Mar-Apr", 5: "May", 6: "Jun", 7: "Jul", 8: "Aug", 9: "Sep-Oct"})
    fm["side"] = fm.side.map({"batting": "hitters", "pitching": "pitchers"})
    R.table("t3_free_pickup_rate_by_month", "The same by month of pickup, all seasons pooled", fm[["side", "month of pickup", "free pickups", "SGP per roster-week", "mean weeks held"]])
    cells = a[a.bid == 0].groupby(["year", "side", "month"]).size()
    KEY["faab_yardstick_cells"] = {"season_side_month_cells": int(len(cells)), "cells_under_10_free_pickups": int((cells < 10).sum()),
                                   "cells_under_5": int((cells < 5).sum()), "median_cell": float(cells.median())}

    def bucket_of(w):
        return np.select([(w >= lo) & (w < hi) for lo, hi, _ in BUCKETS], [n for _, _, n in BUCKETS], default="")

    paid["bucket"] = bucket_of(paid.weeks_left.values)
    labels = [n for _, _, n in BUCKETS]

    # bootstrap: resample team-seasons, recompute the free-pickup yardstick each time
    sets = cluster_sets(a.cluster.values, B_POOLED, seed=41)
    a_bucket = bucket_of(a.weeks_left.values)

    def per_unit(frame_excess, frame, mask):
        u = frame.bid.values[mask].sum()
        return frame_excess[mask].sum() / u if u > 0 else np.nan

    boots = []
    for idx in sets:
        b = a.iloc[idx]
        ex = add_excess(b)
        boots.append((b[["bid", "weeks_left"]], ex, a_bucket[idx]))

    rows = []
    for lab in labels + ["all paid adds"]:
        mk_pool = (a.bid.values > 0) & ((a_bucket == lab) if lab != "all paid adds" else True)
        row = {"weeks left": lab, "paid adds": int(mk_pool.sum()), "units": int(a.bid.values[mk_pool].sum()),
               "mean weeks held": float(a.weeks_held.values[mk_pool].mean()),
               "SGP above a free pickup, per add": float(a.excess.values[mk_pool].mean()),
               "per unit": per_unit(a.excess.values, a, mk_pool)}
        bs = [per_unit(ex, b, (b.bid.values > 0) & ((bk == lab) if lab != "all paid adds" else True)) for b, ex, bk in boots]
        row["lo"], row["hi"] = np.nanpercentile(bs, 5), np.nanpercentile(bs, 95)
        for y in YEARS:
            mk = mk_pool & (a.year.values == y)
            row[str(y)] = per_unit(a.excess.values, a, mk)
        row["shipped schedule"] = float(np.average(lam_shipped(a.weeks_left.values[mk_pool]), weights=a.bid.values[mk_pool]))
        row["November anchors"] = float(np.average(lam_anchors(a.weeks_left.values[mk_pool], NOV_ANCHORS, NOV_FLOOR), weights=a.bid.values[mk_pool]))
        if live_schedule_differs():
            row["move_value.py at run time"] = float(np.average(lam_live(a.weeks_left.values[mk_pool]), weights=a.bid.values[mk_pool]))
        rows.append(row)
    t = pd.DataFrame(rows)
    R.table("t3_per_unit_by_weeks_left", "Realized SGP above the average free pickup, per unit bid", t,
            note="Value is counted while the player stayed on the roster that bought him. Seasons are columns. "
                 "'Shipped schedule' is the unit-weighted value of the October step schedule (0.15 / 0.05 / 0) for the same adds; "
                 "'November anchors' is the same for the smoothed schedule (0.15 at 18 weeks, 0.05 at 13, 0.02 at 4, floor 0.02)."
                 + (f" The last column is {live_label()}." if live_schedule_differs() else ""))
    KEY["faab_by_weeks"] = {r["weeks left"]: {"n": int(r["paid adds"]), "units": int(r["units"]), "per_unit": round(r["per unit"], 3),
                                              "ci": [round(r["lo"], 3), round(r["hi"], 3)], "per_add": round(r["SGP above a free pickup, per add"], 3),
                                              "by_year": {str(y): (None if pd.isna(r[str(y)]) else round(r[str(y)], 3)) for y in YEARS},
                                              "shipped": round(r["shipped schedule"], 3), "november_anchors": round(r["November anchors"], 3)} for _, r in t.iterrows()}
    cnt = paid.groupby(["bucket", "year"]).agg(n=("bid", "size"), units=("bid", "sum")).reset_index()
    cnt.to_csv(dl.TABLES / "t3_counts_by_weeks_left_and_season.csv", index=False)

    # season totals with intervals
    rows = []
    for y in YEARS:
        ay = a[a.year == y].reset_index(drop=True)
        ss = cluster_sets(ay.cluster.values, B_CELL, seed=43)
        bs = []
        for idx in ss:
            b = ay.iloc[idx]
            ex = add_excess(b)
            pm = b.bid.values > 0
            bs.append(ex[pm].sum() / b.bid.values[pm].sum())
        pm = ay.bid.values > 0
        e18 = (ay.weeks_left.values >= 18) & pm
        l18 = (ay.weeks_left.values < 18) & pm
        rows.append({"season": y, "teams": ctx.n_teams[y], "paid adds": int(pm.sum()), "units": int(ay.bid.values[pm].sum()),
                     "median bid": float(np.median(ay.bid.values[pm])),
                     "share of units spent with 18+ weeks left": float(ay.bid.values[e18].sum() / ay.bid.values[pm].sum()),
                     "per unit, all": float(ay.excess.values[pm].sum() / ay.bid.values[pm].sum()),
                     "lo": np.percentile(bs, 5), "hi": np.percentile(bs, 95),
                     "per unit, 18+ weeks left": float(ay.excess.values[e18].sum() / ay.bid.values[e18].sum()),
                     "per unit, under 18 weeks": float(ay.excess.values[l18].sum() / ay.bid.values[l18].sum())})
    ts = pd.DataFrame(rows)
    R.table("t3_per_unit_by_season", "Per-unit return by season", ts)
    KEY["faab_by_season"] = {str(int(r["season"])): {"per_unit": round(r["per unit, all"], 3), "ci": [round(r["lo"], 3), round(r["hi"], 3)],
                                                "early": round(r["per unit, 18+ weeks left"], 3), "late": round(r["per unit, under 18 weeks"], 3)}
                             for _, r in ts.iterrows()}

    # early minus late, pooled
    pe = [per_unit(ex, b, (b.bid.values > 0) & (b.weeks_left.values >= 18)) - per_unit(ex, b, (b.bid.values > 0) & (b.weeks_left.values < 18)) for b, ex, _ in boots]
    pm_ = a.bid.values > 0
    KEY["faab_early_minus_late"] = {
        "early": round(per_unit(a.excess.values, a, pm_ & (a.weeks_left.values >= 18)), 3),
        "late": round(per_unit(a.excess.values, a, pm_ & (a.weeks_left.values < 18)), 3),
        "diff_ci": [round(np.nanpercentile(pe, 5), 3), round(np.nanpercentile(pe, 95), 3)],
        "p_early_higher": round(float(np.nanmean(np.array(pe) > 0)), 3)}
    for lo, hi, nm in [(18, 99, "18 plus"), (8, 18, "8 to 18"), (-1, 8, "under 8")]:
        bs = [per_unit(ex, b, (b.bid.values > 0) & (b.weeks_left.values >= lo) & (b.weeks_left.values < hi)) for b, ex, _ in boots]
        mk = pm_ & (a.weeks_left.values >= lo) & (a.weeks_left.values < hi)
        KEY.setdefault("faab_shipped_bands", {})[nm] = {"n": int(mk.sum()), "units": int(a.bid.values[mk].sum()),
                                                        "per_unit": round(per_unit(a.excess.values, a, mk), 3),
                                                        "ci": [round(np.nanpercentile(bs, 5), 3), round(np.nanpercentile(bs, 95), 3)]}

    # three-week bins
    paid["bin3"] = (np.minimum(paid.weeks_left.values, 26.99) // 3 * 3).astype(int)
    rows = []
    for b3, g in paid.groupby("bin3"):
        bs = [per_unit(ex, b, (b.bid.values > 0) & ((np.minimum(b.weeks_left.values, 26.99) // 3 * 3).astype(int) == b3)) for b, ex, _ in boots]
        rows.append({"weeks left": f"{b3} to {b3 + 3}", "paid adds": len(g), "units": int(g.bid.sum()), "mean bid": g.bid.mean(),
                     "per add": g.excess.mean(), "per unit": g.excess.sum() / g.bid.sum(),
                     "lo": np.nanpercentile(bs, 5), "hi": np.nanpercentile(bs, 95),
                     "per add per week held": g.excess.sum() / g.weeks_held.sum(),
                     "shipped": float(np.average(lam_shipped(g.weeks_left.values), weights=g.bid.values))})
    t3 = pd.DataFrame(rows).iloc[::-1].reset_index(drop=True)
    R.table("t3_per_unit_three_week_bins", "The same in three-week bins (all seasons)", t3)
    KEY["faab_three_week"] = {r["weeks left"]: {"n": int(r["paid adds"]), "per_unit": round(r["per unit"], 3), "ci": [round(r["lo"], 3), round(r["hi"], 3)]}
                              for _, r in t3.iterrows()}

    # by bid size
    paid["size"] = pd.cut(paid.bid, [0, 1, 4, 9, 19, 500], labels=["1", "2 to 4", "5 to 9", "10 to 19", "20 or more"])
    rows = []
    for sz, g in paid.groupby("size", observed=True):
        lo_, hi_ = {"1": (1, 1), "2 to 4": (2, 4), "5 to 9": (5, 9), "10 to 19": (10, 19), "20 or more": (20, 500)}[str(sz)]
        bs = [per_unit(ex, b, (b.bid.values >= lo_) & (b.bid.values <= hi_)) for b, ex, _ in boots]
        rows.append({"bid (units)": str(sz), "paid adds": len(g), "units": int(g.bid.sum()), "per add": g.excess.mean(),
                     "per unit": g.excess.sum() / g.bid.sum(), "lo": np.nanpercentile(bs, 5), "hi": np.nanpercentile(bs, 95),
                     "share with 18+ weeks left": float((g.weeks_left >= 18).mean())})
    tb = pd.DataFrame(rows)
    R.table("t3_per_unit_by_bid_size", "By size of bid (all seasons)", tb)
    KEY["faab_by_bid"] = {r["bid (units)"]: {"n": int(r["paid adds"]), "per_unit": round(r["per unit"], 3), "ci": [round(r["lo"], 3), round(r["hi"], 3)],
                                             "per_add": round(r["per add"], 3)} for _, r in tb.iterrows()}
    # weeks left x bid size
    paid["early"] = np.where(paid.weeks_left >= 18, "18+ weeks left", "under 18 weeks")
    paid["small"] = np.where(paid.bid <= 4, "bids of 1 to 4", "bids of 5 or more")
    x = paid.groupby(["early", "small"]).apply(lambda g: pd.Series({"paid adds": len(g), "units": g.bid.sum(), "per add": g.excess.mean(),
                                                                     "per unit": g.excess.sum() / g.bid.sum()}), include_groups=False).reset_index()
    R.table("t3_per_unit_timing_by_size", "Timing against bid size", x)
    KEY["faab_timing_by_size"] = {f"{r['early']} | {r['small']}": {"n": int(r["paid adds"]), "per_unit": round(r["per unit"], 3), "per_add": round(r["per add"], 3)}
                                  for _, r in x.iterrows()}

    # small bids against larger ones, by season and with intervals
    rows = []
    small_all, big_all = (a.bid.values >= 1) & (a.bid.values <= 4), a.bid.values >= 5
    for lab, mk0 in [(str(y), a.year.values == y) for y in YEARS] + [("all six", np.ones(len(a), bool)),
                                                                      ("all six, 18+ weeks left", a.weeks_left.values >= 18),
                                                                      ("all six, under 18 weeks", a.weeks_left.values < 18)]:
        row = {"season": lab, "bids of 1 to 4": int((small_all & mk0).sum()), "units ": int(a.bid.values[small_all & mk0].sum()),
               "per unit, 1 to 4": per_unit(a.excess.values, a, small_all & mk0),
               "bids of 5+": int((big_all & mk0).sum()), "units": int(a.bid.values[big_all & mk0].sum()),
               "per unit, 5+": per_unit(a.excess.values, a, big_all & mk0),
               "per add, 1 to 4": float(a.excess.values[small_all & mk0].mean()), "per add, 5+": float(a.excess.values[big_all & mk0].mean())}
        if lab.startswith("all six"):
            sel = {"all six": lambda b: np.ones(len(b), bool), "all six, 18+ weeks left": lambda b: b.weeks_left.values >= 18,
                   "all six, under 18 weeks": lambda b: b.weeks_left.values < 18}[lab]
            ds, bsm, bbg = [], [], []
            for b, ex, _ in boots:
                m0 = sel(b)
                sm = per_unit(ex, b, (b.bid.values >= 1) & (b.bid.values <= 4) & m0)
                bg = per_unit(ex, b, (b.bid.values >= 5) & m0)
                ds.append(sm - bg); bsm.append(sm); bbg.append(bg)
            row.update({"1 to 4: lo": np.nanpercentile(bsm, 5), "1 to 4: hi": np.nanpercentile(bsm, 95),
                        "5+: lo": np.nanpercentile(bbg, 5), "5+: hi": np.nanpercentile(bbg, 95),
                        "difference lo": np.nanpercentile(ds, 5), "difference hi": np.nanpercentile(ds, 95),
                        "P(small bids return more per unit)": float(np.nanmean(np.array(ds) > 0))})
        rows.append(row)
    tsz = pd.DataFrame(rows)
    R.table("t3_small_vs_large_bids", "Bids of 1 to 4 units against bids of 5 or more", tsz)
    KEY["faab_small_vs_large"] = {r["season"]: {k: (None if isinstance(v, float) and pd.isna(v) else (round(float(v), 3) if isinstance(v, (float, np.floating)) else int(v)))
                                                for k, v in r.items() if k != "season"} for r in rows}
    KEY["faab_units_share_in_bids_of_5_plus"] = round(float(a.bid.values[big_all].sum() / a.bid.values[a.bid.values > 0].sum()), 3)

    # ----- schedules
    w, u, e = paid.weeks_left.values, paid.bid.values.astype(float), paid.excess.values
    fits = fit_schedules(w, u, e)
    grid_w = np.array([26.0, 22.0, 18.0, 14.0, 10.0, 6.0, 2.0])
    fb = {k: [] for k in fits}
    fpar = {k: [] for k in fits}
    for b, ex, _ in boots:
        pm = b.bid.values > 0
        f2 = fit_schedules(b.weeks_left.values[pm], b.bid.values[pm].astype(float), ex[pm])
        for k, (kind, par) in f2.items():
            fb[k].append(lam_eval(kind, par, grid_w))
            fpar[k].append(par)
    rows = [{"schedule": STEP_LABEL, "fitted": "none", **{f"{int(x)} weeks left": v for x, v in zip(grid_w, lam_shipped(grid_w))}},
            {"schedule": NOV_LABEL, "fitted": "none", **{f"{int(x)} weeks left": v for x, v in zip(grid_w, lam_anchors(grid_w, NOV_ANCHORS, NOV_FLOOR))}}]
    if live_schedule_differs():
        rows.append({"schedule": live_label(), "fitted": "none", **{f"{int(x)} weeks left": v for x, v in zip(grid_w, lam_live(grid_w))}})
        KEY["faab_live_schedule"] = {"label": live_label(), "at_weeks": {str(int(x)): round(float(v), 3) for x, v in zip(grid_w, lam_live(grid_w))}}
    for k, (kind, par) in fits.items():
        vals = lam_eval(kind, par, grid_w)
        arr = np.array(fb[k])
        desc = {"flat": lambda p: f"{p[0]:.3f}", "step": lambda p: " / ".join(f"{v:.3f}" for v in p),
                "line0": lambda p: f"{p[0]:.4f} x weeks", "line": lambda p: f"{p[0]:.3f} + {p[1]:.4f} x weeks",
                "power": lambda p: f"{p[0]:.4f} x weeks^{p[1]:.2f}",
                "anchors": lambda p: " / ".join(f"{v:.3f}" for v in p) + " at 18 / 13 / 4 weeks"}[kind](par)
        rows.append({"schedule": k, "fitted": desc, **{f"{int(x)} weeks left": v for x, v in zip(grid_w, vals)}})
        rows.append({"schedule": "  90% interval", "fitted": "",
                     **{f"{int(x)} weeks left": f"{np.percentile(arr[:, i], 5):.3f} to {np.percentile(arr[:, i], 95):.3f}" for i, x in enumerate(grid_w)}})
    tf = pd.DataFrame(rows)
    R.table("t3_schedule_fits", "SGP per unit under each schedule, fitted on all six seasons", tf,
            note="Weighted least squares on paid adds: excess SGP = schedule(weeks left) x units, with error variance "
                 "proportional to units.")
    KEY["faab_fits"] = {k: {"kind": kind, "par": [round(float(p), 5) for p in par],
                            "at_weeks": {str(int(x)): round(float(v), 3) for x, v in zip(grid_w, lam_eval(kind, par, grid_w))},
                            "ci_at_weeks": {str(int(x)): [round(float(np.percentile(np.array(fb[k])[:, i], 5)), 3),
                                                          round(float(np.percentile(np.array(fb[k])[:, i], 95)), 3)] for i, x in enumerate(grid_w)}}
                        for k, (kind, par) in fits.items()}
    for k in ("anchors at 18 / 13 / 4 weeks, all three fitted", "anchors, first kept at 0.15, later two fitted"):
        arr = np.array(fpar[k])
        KEY.setdefault("faab_anchor_fits", {})[k] = {
            "anchors": {f"{int(wk)} weeks": round(float(v), 3) for wk, v in zip(ANCHOR_WEEKS, fits[k][1])},
            "ci": {f"{int(wk)} weeks": [round(float(np.percentile(arr[:, i], 5)), 3), round(float(np.percentile(arr[:, i], 95)), 3)]
                   for i, wk in enumerate(ANCHOR_WEEKS)}}
    slope = np.array(fpar["straight line with a floor"])[:, 1]
    KEY["faab_line_slope"] = {"slope_per_week": round(fits["straight line with a floor"][1][1], 5),
                              "ci": [round(float(np.percentile(slope, 5)), 5), round(float(np.percentile(slope, 95)), 5)],
                              "share_of_resamples_with_price_rising_in_weeks_left": round(float((slope > 0).mean()), 3)}
    pw = np.array(fpar["power curve"])[:, 1]
    KEY["faab_power_exponent"] = {"exponent": round(fits["power curve"][1][1], 2),
                                  "ci": [round(float(np.percentile(pw, 5)), 2), round(float(np.percentile(pw, 95)), 2)]}

    # held-out season test
    rows = []
    extra = [live_label()] if live_schedule_differs() else []
    cell_err = {k: [] for k in list(fits) + [STEP_LABEL, NOV_LABEL] + extra + ["A unit is worth nothing"]}
    loss = {k: [] for k in cell_err}
    for held in YEARS:
        b = a[a.year != held]
        ex = add_excess(b)
        pm = b.bid.values > 0
        f2 = fit_schedules(b.weeks_left.values[pm], b.bid.values[pm].astype(float), ex[pm])
        te = paid[paid.year == held]
        wt, ut, et = te.weeks_left.values, te.bid.values.astype(float), te.excess.values
        sched = {**{k: lam_eval(kind, par, wt) for k, (kind, par) in f2.items()},
                 STEP_LABEL: lam_shipped(wt), NOV_LABEL: lam_anchors(wt, NOV_ANCHORS, NOV_FLOOR),
                 "A unit is worth nothing": np.zeros(len(wt))}
        if extra:
            sched[extra[0]] = lam_live(wt)
        for k, lam in sched.items():
            loss[k].append(float((((et - lam * ut) ** 2) / ut).sum()))
            for lab in labels:
                mk = te.bucket.values == lab
                if ut[mk].sum() > 0:
                    cell_err[k].append((ut[mk].sum(), et[mk].sum() / ut[mk].sum() - (lam[mk] * ut[mk]).sum() / ut[mk].sum()))
    ship_loss = np.array(loss[STEP_LABEL])
    for k in cell_err:
        ce = np.array(cell_err[k])
        lk = np.array(loss[k])
        rows.append({"schedule (fitted on the other five seasons)": k,
                     "held-out squared error, shipped = 100": 100 * lk.sum() / ship_loss.sum(),
                     "seasons with lower error than shipped": int((lk < ship_loss).sum()) if k != STEP_LABEL else np.nan,
                     "fitted": "no" if (k in (STEP_LABEL, NOV_LABEL) or k.startswith("move_value") or k.startswith("A unit")) else "on the other five seasons",
                     "typical miss per unit by season and weeks-left band": float(np.sqrt(np.average(ce[:, 1] ** 2, weights=ce[:, 0]))),
                     "mean miss per unit (realized minus schedule)": float(np.average(ce[:, 1], weights=ce[:, 0]))})
    th = pd.DataFrame(rows).rename(columns={"schedule (fitted on the other five seasons)": "schedule"})
    th = th.rename(columns={"held-out squared error, shipped = 100": "held-out squared error, October step = 100",
                            "seasons with lower error than shipped": "seasons with lower error than the October step"})
    R.table("t3_schedule_held_out", "Each schedule scored on the season it did not see", th,
            note="'Typical miss' is the unit-weighted root-mean-square gap between realized and scheduled SGP per unit "
                 "across the 24 season-by-band cells.")
    KEY["faab_held_out"] = {r.iloc[0]: {"sq_err_vs_shipped": round(r["held-out squared error, October step = 100"], 2),
                                        "seasons_better": None if pd.isna(r["seasons with lower error than the October step"]) else int(r["seasons with lower error than the October step"]),
                                        "cell_rmse": round(r["typical miss per unit by season and weeks-left band"], 3),
                                        "mean_miss": round(r["mean miss per unit (realized minus schedule)"], 3)} for _, r in th.iterrows()}

    # robustness
    rows = []
    variants = {"As above (while rostered; month profile pooled over seasons)": add_excess(a),
                "Yardstick: separate rate per season, side and month, 5+ pickups": add_excess(a, "cells"),
                "Yardstick: the same with no minimum (the 2026 audit's)": add_excess(a, "cells_all"),
                "Yardstick: one rate per season and side": add_excess(a, "season"),
                "Held to season end instead of while rostered": add_excess(a.assign(weeks_ros=a.weeks_left.clip(lower=0)), value="sgp_ros", weeks="weeks_ros")}
    for nm, ex in variants.items():
        row = {"variant": nm}
        for lab in labels + ["all paid adds"]:
            mk = (a.bid.values > 0) & ((a_bucket == lab) if lab != "all paid adds" else True)
            row[lab] = per_unit(ex, a, mk)
        rows.append(row)
    for nm, mk0 in [("Hitters only", a.side.values == "batting"), ("Pitchers only", a.side.values == "pitching"),
                    ("15-team seasons (2021 to 2023)", a.year.values <= 2023), ("12 or 13 teams (2024 to 2026)", a.year.values >= 2024),
                    ("Without Trade Winds", a.team.values != "Trade Winds"), ("Bids of 1 to 4 units", a.bid.values <= 4), ("Bids of 5 or more", a.bid.values >= 5)]:
        row = {"variant": nm}
        for lab in labels + ["all paid adds"]:
            mk = (a.bid.values > 0) & mk0 & ((a_bucket == lab) if lab != "all paid adds" else True)
            row[lab] = per_unit(a.excess.values, a, mk)
        rows.append(row)
    tr_ = pd.DataFrame(rows)
    # the same yardsticks for 2026 alone, with 18+ weeks left (the figure behind the shipped 0.15)
    e26 = (a.year.values == 2026) & (a.bid.values > 0) & (a.weeks_left.values >= 18)
    KEY["faab_2026_early_by_yardstick"] = {nm: round(per_unit(ex, a, e26), 3) for nm, ex in variants.items()}
    R.table("t3_robustness", "Per-unit return by weeks left under other definitions and subsets", tr_,
            note="2026 alone with 18 or more weeks left, by yardstick: " + "; ".join(f"{nm}: {v:.3f}" for nm, v in KEY["faab_2026_early_by_yardstick"].items()) + ".")
    KEY["faab_robustness"] = {r["variant"]: {k: round(float(v), 3) for k, v in r.items() if k != "variant"} for _, r in tr_.iterrows()}

    # spending pattern
    sp = paid.assign(m=pd.to_datetime(paid.date).dt.month).groupby("year").apply(
        lambda g: pd.Series({"units spent": g.bid.sum(), "by end of May": g.bid[g.m <= 5].sum() / g.bid.sum(),
                             "in August and September": g.bid[g.m >= 8].sum() / g.bid.sum(), "median bid": g.bid.median(),
                             "90th percentile bid": g.bid.quantile(0.9)}), include_groups=False).reset_index()
    R.table("t3_spending_pattern", "When the league spent its units", sp)
    paid.drop(columns=["size"]).to_csv(dl.TABLES / "t3_paid_adds_scored.csv", index=False)


# ---------------------------------------------------------------------------
# 4. Sensitivity: sgp_engine's fallback rate baselines instead of per-season ones
# ---------------------------------------------------------------------------
def sensitivity(R: Report, main_key: dict, adds_main: pd.DataFrame):
    R.section("4. Sensitivity: fixed rate baselines (.251 AVG, 3.90 ERA, 1.225 WHIP) for every season")
    ctx = ft.Ctx(base_mode="engine", verbose=False)
    pdt = ft.build_player_dates(ctx)
    sw, pin, pout = ft.build_swaps(ctx, pdt)
    y = sw.y.values
    rows = []
    for lab, e in [("Projection only", delta(pin, pout, wmax=0.0)), ("Shipped blend", delta(pin, pout, wmax=SHIPPED_W)),
                   ("Pace up to 1.0", delta(pin, pout, wmax=1.0)), ("Pace only", delta(pin, pout, wmax=1.0, full_bat=None, full_pit=None)),
                   ("Always add (base rate)", np.ones(len(y)))]:
        rows.append({"rule": lab, "direction right": dir_acc(e, y), "rank corr": np.nan if lab.startswith("Always") else spearman(e, y)})
    t = pd.DataFrame(rows)
    R.table("t4_sensitivity_swaps", "Swap rules with sgp_engine's fallback baselines", t)
    by = pd.DataFrame([{"season": yr, "add was better": dir_acc(np.ones((sw.year == yr).sum()), y[(sw.year == yr).values])} for yr in YEARS])
    R.table("t4_sensitivity_base_rate", "Base rate by season with the fallback baselines", by)
    adds = ft.build_adds(ctx)
    adds["excess"] = add_excess(adds)
    p = adds[adds.bid > 0]
    rows = [{"weeks left": n, "per unit": p[(p.weeks_left >= lo) & (p.weeks_left < hi)].excess.sum() / p[(p.weeks_left >= lo) & (p.weeks_left < hi)].bid.sum()}
            for lo, hi, n in BUCKETS] + [{"weeks left": "all paid adds", "per unit": p.excess.sum() / p.bid.sum()}]
    R.table("t4_sensitivity_faab", "FAAB per-unit return with the fallback baselines", pd.DataFrame(rows))
    # --- reconciling with the October audit's 2026 numbers
    R.section("4b. Reconciling with the October audit's 2026 figures")
    c2 = ft.Ctx(base_mode="engine", verbose=False, den=dl.AUDIT_2026_DENOMS)
    p2 = ft.build_player_dates(c2)
    s2, _, _ = ft.build_swaps(c2, p2)
    y2 = s2.y.values
    rec = [{"scoring": "This backtest (current denominators, per-season baselines)",
            **{str(yr): main_key["base_rate"][str(yr)]["share"] for yr in YEARS}, "all six": main_key["base_rate"]["all six"]["share"]},
           {"scoring": "Fallback baselines, current denominators",
            **{str(yr): dir_acc(np.ones((sw.year == yr).sum()), y[(sw.year == yr).values]) for yr in YEARS}, "all six": dir_acc(np.ones(len(y)), y)},
           {"scoring": "Fallback baselines, denominators as they stood at the audit",
            **{str(yr): dir_acc(np.ones((s2.year == yr).sum()), y2[(s2.year == yr).values]) for yr in YEARS}, "all six": dir_acc(np.ones(len(y2)), y2)}]
    R.table("t4b_base_rate_reconciliation", "Base rate (add beat drop) under different scoring", pd.DataFrame(rec),
            note="The November review quoted 61% for 2026 from the audit's saved table. That table scored two swaps "
                 "involving Zac Thornton as if he never pitched (his name did not match) and one against the wrong Max Muncy.")
    c3 = ft.Ctx(base_mode="engine", verbose=False, den=dl.AUDIT_2026_DENOMS, team=dl.AUDIT_2026_ECON_TEAM)
    a3 = ft.build_adds(c3)
    rr = []
    for lab, frame in [("This backtest's scoring", adds_main), ("Audit-time scoring (old denominators, 5,500 AB / 1,440 IP, fallback baselines)", a3)]:
        for ys, nm in [("cells_all", "separate rate per season, side, month (the audit's)"), ("cells", "the same, cells of 5+ pickups"),
                       ("profile", "month profile pooled over seasons"), ("season", "one rate per season and side")]:
            ex = add_excess(frame, ys)
            pm = frame.bid.values > 0
            e26 = pm & (frame.year.values == 2026) & (frame.weeks_left.values >= 18)
            l26 = pm & (frame.year.values == 2026) & (frame.weeks_left.values < 18)
            eall = pm & (frame.weeks_left.values >= 18)
            rr.append({"scoring": lab, "free-pickup yardstick": nm,
                       "2026, 18+ weeks left": ex[e26].sum() / frame.bid.values[e26].sum(),
                       "2026, under 18 weeks": ex[l26].sum() / frame.bid.values[l26].sum(),
                       "all six seasons, 18+ weeks left": ex[eall].sum() / frame.bid.values[eall].sum()})
    t_rec = pd.DataFrame(rr)
    R.table("t4b_faab_reconciliation", "FAAB per-unit return for 2026 under the audit's settings and under this backtest's", t_rec,
            note="The audit reported 0.166 for 2026 adds with 18 or more weeks left.")
    KEY["reconciliation"] = {"base_rate": rec, "faab_2026": rr}
    KEY["sensitivity_fallback_baselines"] = {"swaps": {r["rule"]: {"dir": round(r["direction right"], 3), "rho": None if pd.isna(r["rank corr"]) else round(r["rank corr"], 3)} for r in t.to_dict("records")},
                                             "base_rate_by_season": {str(r["season"]): round(r["add was better"], 3) for r in by.to_dict("records")},
                                             "faab": {r["weeks left"]: round(r["per unit"], 3) for r in rows}}


# ---------------------------------------------------------------------------
def main():
    t0 = time.time()
    R = Report()
    ctx = ft.Ctx()
    pdt = ft.build_player_dates(ctx)
    sw, pin, pout = ft.build_swaps(ctx, pdt)
    adds = ft.build_adds(ctx)
    KEY["constants_under_test"] = {"PACE_WEIGHT_MAX": SHIPPED_W, "PACE_FULL_SAMPLE": {"batting": SHIPPED_FULL[0], "pitching": SHIPPED_FULL[1]},
                                   "LAMBDA_SCHEDULE": SHIPPED_LAMBDA, "sgp_denominators": ctx.sgp[2026].den}
    KEY["move_value_at_run_time"] = LIVE
    if "error" not in LIVE:
        # the backtest's weight function must reproduce move_value.pace_weight when the constants agree
        if LIVE["PACE_WEIGHT_MAX"] == SHIPPED_W and (LIVE["PACE_FULL_SAMPLE"]["batting"], LIVE["PACE_FULL_SAMPLE"]["pitching"]) == SHIPPED_FULL:
            chk = np.array([mv.pace_weight(sd, x) for sd, x in zip(pin.df.side.values[:300], pin.df["sample"].values[:300])])
            assert np.allclose(chk, ft.pace_w(pin, SHIPPED_W, *SHIPPED_FULL)[:300]), "pace weight formula no longer matches move_value.pace_weight"
            KEY["move_value_at_run_time"]["pace_weight_formula_matches"] = True
        else:
            print("[note] move_value.py now holds different pace constants from the ones under test:", LIVE)
        if live_schedule_differs():
            print("[note] move_value.py holds a FAAB schedule that matches neither pinned version; scored as an extra row:", live_label())
        if LIVE["LAMBDA_FLOOR"] is not None:
            # the backtest's interpolation must reproduce move_value.sgp_per_unit as the file stands
            from datetime import timedelta
            end = dl.season_dates(2027)[1]
            wk = np.array([25.0, 18.0, 16.2, 13.0, 9.5, 4.0, 1.0])
            got = np.array([mv.sgp_per_unit(2027, end - timedelta(days=int(round(x * 7)))) for x in wk])
            want = lam_live(np.array([round(x * 7) / 7.0 for x in wk]))
            assert np.allclose(got, want, atol=1e-9), "schedule interpolation no longer matches move_value.sgp_per_unit"
            KEY["move_value_at_run_time"]["sgp_per_unit_interpolation_matches"] = True
    else:
        print("[note] move_value.py could not be imported:", LIVE["error"])

    coverage(ctx, pdt, sw, adds, R)
    standin_check(ctx, pdt, R)
    base_rate(sw, R)
    rules = swaps_pooled(sw, pin, pout, R)
    swaps_by_cell(sw, rules, R)
    swaps_grid_and_loso(sw, pin, pout, R)
    pickup_ranking(pdt, R)
    verdicts(sw, rules, R)
    usage_variant(sw, pin, pout, R)
    bridge_2026(sw, pin, pout, R)
    category_swaps(sw, pin, pout, R)
    category_players(pdt, R)
    category_designs(sw, pin, pout, R)
    faab(adds, ctx, R)
    sensitivity(R, KEY, adds)

    sw.to_csv(dl.TABLES / "swaps_scored.csv", index=False)
    R.write()
    json.dump(KEY, open(HERE / "key_numbers.json", "w"), indent=1, default=float)
    print(f"\nDone in {time.time() - t0:.0f}s. Tables: {dl.TABLES}")


if __name__ == "__main__":
    main()
