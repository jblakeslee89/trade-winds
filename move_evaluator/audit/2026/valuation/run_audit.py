"""Entry point: regenerate every table in the 2026 valuation audit.

    /opt/anaconda3/bin/python3 run_audit.py            # uses cached snapshot
    /opt/anaconda3/bin/python3 run_audit.py --rebuild  # re-extract draft-day code

Outputs (all under this folder):
    draft_2026_rosters.csv   reconciled 2026 draft rosters (from CBS page)
    tables/*.csv             every table as CSV
    tables.md                every table as markdown, in FINDINGS.md order
    player_values_2026.csv   one row per player: predictors and realized values
"""
from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm as _norm
from scipy.stats import pearsonr, spearmanr

warnings.filterwarnings("ignore")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import inputs as I  # noqa: E402
import parse_cbs_draft  # noqa: E402
import valuation_core as V  # noqa: E402

TABLES = HERE / "tables"
TABLES.mkdir(exist_ok=True)
MD: list[str] = []
RNG = np.random.default_rng(2026)
CATS = ["avg", "hr", "r", "rbi", "sb", "era", "whip", "w", "k", "sv"]
NB, NP = I.HIT_SPOTS * I.N_TEAMS, I.PIT_SPOTS * I.N_TEAMS


def emit(name: str, df: pd.DataFrame, title: str, note: str = "", index: bool = False,
         floatfmt: str = ".2f") -> None:
    df.to_csv(TABLES / f"{name}.csv", index=index)
    MD.append(f"### {name}: {title}\n")
    if note:
        MD.append(note + "\n")
    MD.append(df.to_markdown(index=index, floatfmt=floatfmt) + "\n")


def egap(n: int) -> float:
    """Expected gap between adjacent teams, in SD units, for n normal draws."""
    x = np.linspace(-8, 8, 20001)
    F = _norm.cdf(x)
    return float(np.trapezoid(1 - F ** n - (1 - F) ** n, x) / (n - 1))


# ===========================================================================
# Shared data
# ===========================================================================

def build_context() -> dict:
    ctx: dict = {}
    # 2026 draft rosters from the CBS page
    rost = parse_cbs_draft.reconcile(parse_cbs_draft.parse_raw())
    rost.to_csv(HERE / "draft_2026_rosters.csv", index=False)
    rost["k"] = rost["player_name"].map(I.norm)
    ctx["rost"] = rost

    P = I.load_preseason()
    ctx["P"] = P
    pb = P["bat"][P["bat"]["team"].isin(I.ELIGIBLE_2026)].copy()
    pp = P["pit"][P["pit"]["team"].isin(I.ELIGIBLE_2026)].copy()
    # AB consistent with the PA-adjusted counting stats (H was scaled, AB was not)
    pb["ab_raw"] = pb["ab"]
    pb["ab"] = np.where(pb["avg"] > 0, pb["h"] / pb["avg"], pb["pa"] * 0.9)
    ctx["pb"], ctx["pp"] = pb, pp

    ab, ap = I.load_actuals()
    names_seen = set(rost["k"])
    for t in I.load_transactions():
        for p in t["players"]:
            names_seen.add(I.norm(p["player_name"]))
    for t, ps in I.load_final_rosters().items():
        for p in ps:
            names_seen.add(I.norm(p["player_name"]))
    pre_ids_b, pre_ids_p = set(pb["player_id"]), set(pp["player_id"])

    def elig(df, pre_ids):
        multi = df["team"] == "- - -"
        ok = df["team"].isin(I.ELIGIBLE_2026) | (multi & (df["player_id"].isin(pre_ids) |
                                                          df["k_name"].isin(names_seen)))
        return df[ok].copy()

    ab = elig(ab, pre_ids_b)
    ap = elig(ap, pre_ids_p)
    ctx["ab"], ctx["ap"] = ab, ap
    ctx["st"] = {y: I.standings_table(y) for y in range(2021, 2027)}
    return ctx


def team_ab_ip_estimates(ctx) -> pd.DataFrame:
    """Estimate each 2026 team's AB and IP from its category totals and the
    rates of rostered-calibre players (top 168 hitters by PA, top 108 by IP)."""
    ab, ap, st = ctx["ab"], ctx["ap"], ctx["st"][2026]
    tb = ab.nlargest(NB, "pa")
    tp = ap.nlargest(NP, "ip")
    rates_b = {c: tb[c].sum() / tb["ab"].sum() for c in ["hr", "r", "rbi"]}
    k9 = tp["k"].sum() / tp["ip"].sum()
    w9 = tp["w"].sum() / tp["ip"].sum()
    out = pd.DataFrame(index=st.index)
    out["est_AB"] = np.mean([st[c] / rates_b[c] for c in rates_b], axis=0)
    out["est_IP"] = (st["k"] / k9 + st["w"] / w9) / 2
    return out


def realized_baselines(ctx) -> dict:
    return V.rate_baselines(ctx["ab"], ctx["ap"])


def denominators_sd12(ctx, years) -> dict:
    g12 = egap(12)
    return {c: float(np.mean([ctx["st"][y][c].std(ddof=1) for y in years])) * g12 for c in CATS}


def denominators_current(ctx, years) -> dict:
    """Live method: mean of non-zero adjacent differences, pooled over years."""
    out = {}
    for c in CATS:
        diffs = []
        for y in years:
            v = ctx["st"][y][c].sort_values().values
            d = np.abs(np.diff(v))
            diffs += list(d[d > 0])
        out[c] = float(np.mean(diffs))
    return out


# ===========================================================================
# Player table: predictors and realized values
# ===========================================================================

def build_player_table(ctx) -> pd.DataFrame:
    P, pb, pp, ab, ap = ctx["P"], ctx["pb"], ctx["pp"], ctx["ab"], ctx["ap"]
    tool_den = P["denoms"]

    # ---- realized values (tool method, current AB rule, realized baselines)
    rbase = realized_baselines(ctx)
    ctx["rbase"] = rbase
    real = V.value_sgp(ab, ap, tool_den, rbase, avg_weight="ab")
    real_raw = V.value_sgp(ab, ap, tool_den, rbase, avg_weight="ab", clip=False)
    real["real_raw"] = real_raw["dollars"].values
    real = real.rename(columns={"dollars": "real_sgp_dollar", "total_sgp": "real_sgp"})

    # realized SPG against the actual 2026 standings
    est = team_ab_ip_estimates(ctx)
    ctx["team_est"] = est
    st26 = ctx["st"][2026]
    sig26 = {c: st26[c].std(ddof=1) * egap(12) for c in CATS}
    spg_r = V.value_spg(ab, ap, [(st26, est["est_AB"].mean(), est["est_IP"].mean())], sig26)
    real["real_spg_pts"] = spg_r["spg_ar"].values
    real["real_spg_dollar"] = spg_r["dollars"].values
    real["real_spg_raw"] = spg_r["dollars_raw"].values
    keep = ["player_id", "side", "player_name", "k_name", "team", "real_sgp", "real_sgp_dollar",
            "real_raw", "real_spg_pts", "real_spg_dollar", "real_spg_raw",
            "pa", "ab", "hr", "r", "rbi", "sb", "avg", "ip", "w", "k", "sv", "era", "whip"]
    real = real[keep].rename(columns={c: f"act_{c}" for c in
                                      ["pa", "ab", "hr", "r", "rbi", "sb", "avg", "ip", "w", "k",
                                       "sv", "era", "whip", "team"]})

    # ---- preseason predictors
    v = P["values"].copy()
    pre = v[["player_id", "side", "player_name", "team", "position", "dollar_value",
             "pre_vol_dollar", "base_dollar", "market_value", "forecast_value",
             "consensus_grade", "total_sgp", "pa", "ip", "sv"]].rename(columns={
                 "dollar_value": "tool_final", "pre_vol_dollar": "tool_novol",
                 "base_dollar": "tool_base", "market_value": "tool_mkt_rerun",
                 "forecast_value": "tool_forecast", "total_sgp": "pre_sgp",
                 "sv": "proj_sv", "pa": "proj_pa", "ip": "proj_ip"})
    pre["k"] = pre["player_name"].map(I.norm)

    # SGP with the AVG weighting fix (AB) and consistent AB
    fix = V.value_sgp(pb, pp, tool_den, P["baselines"], avg_weight="ab")
    pre = pre.merge(fix[["player_id", "side", "dollars"]].rename(columns={"dollars": "tool_abfix"}),
                    on=["player_id", "side"], how="left")
    # SGP with joint (implied) split
    jnt = V.value_sgp(pb, pp, tool_den, P["baselines"], avg_weight="ab", joint=True)
    pre = pre.merge(jnt[["player_id", "side", "dollars"]].rename(columns={"dollars": "sgp_joint"}),
                    on=["player_id", "side"], how="left")
    # recommended denominators (sd-based, 12-team scaled, 2023-2025 only: no leakage)
    den_rec_pre = denominators_sd12(ctx, [2023, 2024, 2025])
    ctx["den_rec_pre"] = den_rec_pre
    rec = V.value_sgp(pb, pp, den_rec_pre, P["baselines"], avg_weight="ab")
    pre = pre.merge(rec[["player_id", "side", "dollars"]].rename(columns={"dollars": "sgp_newden"}),
                    on=["player_id", "side"], how="left")
    # z-scores
    z = V.value_zscore(pb, pp)
    pre = pre.merge(z[["player_id", "side", "dollars"]].rename(columns={"dollars": "zscore"}),
                    on=["player_id", "side"], how="left")
    # SPG against 2024 and 2025 standings (pre-draft information only)
    tabs = []
    for y in (2024, 2025):
        s = ctx["st"][y]
        tabs.append((s, est["est_AB"].mean(), est["est_IP"].mean()))
    sig_pre = {c: np.mean([ctx["st"][y][c].std(ddof=1) for y in (2024, 2025)]) * egap(12) for c in CATS}
    spg_p = V.value_spg(pb, pp, tabs, sig_pre)
    pre = pre.merge(spg_p[["player_id", "side", "dollars"]].rename(columns={"dollars": "spg"}),
                    on=["player_id", "side"], how="left")
    # playing time only
    pt_b = V.assign_dollars(pb["pa"].fillna(0), I.BUDGET * I.N_TEAMS * 0.67, NB)
    pt_p = V.assign_dollars(pp["ip"].fillna(0), I.BUDGET * I.N_TEAMS * 0.33, NP)
    ptdf = pd.concat([pd.DataFrame({"player_id": pb["player_id"], "side": "batting", "naive_pt": pt_b}),
                      pd.DataFrame({"player_id": pp["player_id"], "side": "pitching", "naive_pt": pt_p})])
    pre = pre.merge(ptdf, on=["player_id", "side"], how="left")

    # draft-day cheat sheet market $ and NFBC ADP
    cs = I.load_cheat_sheet()
    cs = cs.drop_duplicates(["k", "side"])
    pre = pre.merge(cs[["k", "side", "Mkt$", "$Value"]].rename(columns={"Mkt$": "mkt_cheatsheet",
                                                                         "$Value": "cs_value"}),
                    on=["k", "side"], how="left")
    nf = I.load_nfbc()
    if not nf.empty:
        nf = nf.sort_values("adp").drop_duplicates("k")
        pre = pre.merge(nf[["k", "adp"]], on="k", how="left")
        two_way = pre["k"] == I.norm("Shohei Ohtani")
        pre.loc[two_way & (pre["side"] == "batting"), "adp"] /= 0.67
        pre.loc[two_way & (pre["side"] == "pitching"), "adp"] /= 0.33

    # ---- merge preseason and realized
    M = pre.merge(real, on=["player_id", "side"], how="outer", suffixes=("", "_act"))
    M["player_name"] = M["player_name"].fillna(M["player_name_act"])
    M["k"] = M["k"].fillna(M["k_name"])
    # players with no 2026 line (fewer than 50 PA / 10 IP): zero production
    rb_zero = {"batting": V.dollars_per_unit(real.loc[real.side == "batting", "real_sgp"],
                                             I.BUDGET * I.N_TEAMS * 0.67, NB),
               "pitching": V.dollars_per_unit(real.loc[real.side == "pitching", "real_sgp"],
                                              I.BUDGET * I.N_TEAMS * 0.33, NP)}
    for side, (rate, repl) in rb_zero.items():
        m = (M["side"] == side) & M["real_sgp"].isna()
        M.loc[m, "real_sgp"] = 0.0
        M.loc[m, "real_sgp_dollar"] = 0.0
        M.loc[m, "real_raw"] = 1 + (0 - repl) * rate
    spg_rate_tbl = spg_r.assign(pos=spg_r["spg_ar"] > 0)
    spg_rate = ((spg_rate_tbl["dollars_raw"] - 1) / spg_rate_tbl["spg_ar"]).replace([np.inf, -np.inf], np.nan).dropna().median()
    for side in ("batting", "pitching"):
        m = (M["side"] == side) & M["real_spg_pts"].isna()
        repl = spg_r.loc[spg_r.side == side, "spg"].sort_values(ascending=False).iloc[NB if side == "batting" else NP]
        M.loc[m, "real_spg_pts"] = -repl
        M.loc[m, "real_spg_dollar"] = 0.0
        M.loc[m, "real_spg_raw"] = 1 - repl * spg_rate

    # ---- drafted flag and team (one M row per drafted player; duplicates
    # resolved by MLB team, then by preseason value)
    M = M.reset_index(drop=True)
    M["drafted_by"] = None
    M["source"] = None
    extra = []
    for _, r in ctx["rost"].iterrows():
        cand = M[(M["k"] == r["k"]) & (M["side"] == r["side"]) & M["drafted_by"].isna()]
        if len(cand) > 1:
            mlb = I.CBS_TO_FG.get(str(r.get("mlb_team_oct", "")), str(r.get("mlb_team_oct", "")))
            same = cand[(cand["team"] == mlb) | (cand["act_team"] == mlb)]
            cand = same if len(same) else cand
            cand = cand.assign(_s=cand["tool_final"].fillna(0) + cand["real_sgp_dollar"].fillna(0)).sort_values("_s", ascending=False)
        if len(cand):
            M.loc[cand.index[0], ["drafted_by", "source"]] = [r["team"], r["source"]]
        else:
            rate, repl = rb_zero[r["side"]]
            extra.append({"player_name": r["player_name"], "k": r["k"], "side": r["side"],
                          "drafted_by": r["team"], "source": r["source"], "real_sgp": 0.0,
                          "real_sgp_dollar": 0.0, "real_raw": 1 - repl * rate,
                          "real_spg_dollar": 0.0, "real_spg_raw": np.nan})
    if extra:
        M = pd.concat([M, pd.DataFrame(extra)], ignore_index=True)
    pred_cols = ["tool_final", "tool_novol", "tool_base", "tool_abfix", "sgp_joint", "sgp_newden",
                 "zscore", "spg", "mkt_cheatsheet", "tool_forecast", "naive_pt"]
    for c in pred_cols:
        M[c] = M[c].fillna(0.0)
    M["drafted"] = M["drafted_by"].notna()
    M["in_universe"] = (M["tool_final"] > 0) | M["drafted"] | (M["real_sgp_dollar"] > 0)
    M.to_csv(HERE / "player_values_2026.csv", index=False)
    unmatched = ctx["rost"][~ctx["rost"]["k"].isin(M["k"])]
    ctx["unmatched_drafted"] = unmatched
    ctx["pred_cols"] = pred_cols
    return M


# ===========================================================================
# Q1: SGP denominators
# ===========================================================================

def q1(ctx, M):
    st = ctx["st"]
    tool = ctx["P"]["denoms"]
    rows = []
    for y in range(2021, 2027):
        r = {"year": y, "teams": len(st[y])}
        r.update(denominators_current(ctx, [y]))
        rows.append(r)
    per = pd.DataFrame(rows)
    pooled25 = denominators_current(ctx, range(2021, 2026))
    pooled26 = denominators_current(ctx, range(2021, 2027))
    sd12_23_26 = denominators_sd12(ctx, range(2023, 2027))
    tbl = per.copy()
    for lab, d in [("tool file (2021-25)", tool), ("live method 2021-25 recomputed", pooled25),
                   ("live method 2021-26", pooled26), ("recommended: SD x 12-team gap, 2023-26", sd12_23_26)]:
        r = {"year": lab, "teams": ""}
        r.update(d)
        tbl = pd.concat([tbl, pd.DataFrame([r])], ignore_index=True)
    tbl = tbl[["year", "teams"] + CATS]
    emit("T1_1_denominators", tbl, "SGP denominators by year and pooled",
         "Live method = mean adjacent gap = (best - worst)/(n - 1) when there are no ties. "
         "2021-23 had 15 teams, 2024-25 had 13, 2026 had 12.", floatfmt=".4f")

    # method comparison: CV and n adjustment
    rows = []
    for c in CATS:
        r = {"cat": c}
        for m in ("range", "ols", "sd12"):
            vals = []
            for y in range(2021, 2027):
                s = st[y]
                n = len(s)
                v = s[c].sort_values().values
                if m == "range":
                    vals.append((v[-1] - v[0]) / (n - 1))
                elif m == "ols":
                    vals.append(abs(np.polyfit(np.arange(n), v, 1)[0]) * egap(12) / egap(n))
                else:
                    vals.append(s[c].std(ddof=1) * egap(12))
            vals = np.array(vals)
            r[f"{m}_cv"] = vals.std(ddof=1) / vals.mean()
        early = np.mean([st[y][c].std(ddof=1) * egap(12) for y in (2021, 2022)])
        late = np.mean([st[y][c].std(ddof=1) * egap(12) for y in (2023, 2024, 2025, 2026)])
        r["sd12_2021_22"] = early
        r["sd12_2023_26"] = late
        r["late_vs_early"] = late / early
        rows.append(r)
    emit("T1_2_method_stability", pd.DataFrame(rows),
         "Year-to-year variability (coefficient of variation) by estimator, and the 2023 rule-change shift",
         "range = live method; ols = slope of category total on rank, scaled to 12 teams; "
         "sd12 = SD of team totals x expected adjacent gap for 12 teams (0.296 SD).", floatfmt=".3f")

    # forward validation
    def est(y, c, m):
        s = st[y]
        n = len(s)
        v = s[c].sort_values().values
        if m == "range":
            return (v[-1] - v[0]) / (n - 1)
        if m == "ols12":
            return abs(np.polyfit(np.arange(n), v, 1)[0]) * egap(12) / egap(n)
        return s[c].std(ddof=1) * egap(12)

    cands = {
        "live method, all prior years": lambda Y, c: np.mean([est(y, c, "range") for y in range(2021, Y)]),
        "OLS slope x12, all prior years": lambda Y, c: np.mean([est(y, c, "ols12") for y in range(2021, Y)]),
        "SD x12, all prior years": lambda Y, c: np.mean([est(y, c, "sd12") for y in range(2021, Y)]),
        "SD x12, 2023+ prior years": lambda Y, c: np.mean([est(y, c, "sd12") for y in range(max(2023, Y - 3), Y)]),
        "live method, last year only": lambda Y, c: est(Y - 1, c, "range"),
    }
    rows = []
    for name, f in cands.items():
        r = {"candidate": name}
        for truth in ("ols12", "sd12"):
            errs, rels = [], []
            for Y in (2024, 2025, 2026):
                ratio = np.array([f(Y, c) / est(Y, c, truth) for c in CATS])
                errs.append(np.mean(np.abs(ratio - 1)))
                rels.append(np.mean(np.abs(ratio / np.exp(np.log(ratio).mean()) - 1)))
            r[f"abs_err_vs_{truth}"] = np.mean(errs)
            r[f"weight_err_vs_{truth}"] = np.mean(rels)
        rows.append(r)
    emit("T1_3_forward_validation", pd.DataFrame(rows),
         "Out-of-sample error predicting the next season's denominators (targets 2024, 2025, 2026)",
         "abs_err = mean |predicted/actual - 1| over the 10 categories. weight_err removes the common "
         "scale (which cancels out in dollar values) and measures error in relative category weights, "
         "the part that changes player values.", floatfmt=".3f")

    # effect on preseason values
    pb, pp, base = ctx["pb"], ctx["pp"], ctx["P"]["baselines"]
    ref = V.value_sgp(pb, pp, tool, base, avg_weight="ab")
    rows, movers = [], []
    est = ctx["team_est"]
    tab_, tip_ = float(round(est["est_AB"].mean(), -1)), float(round(est["est_IP"].mean(), -1))
    variants = [("live method 2021-26", pooled26, 5500.0, 1440.0),
                ("SD x12, 2023-26", sd12_23_26, 5500.0, 1440.0),
                (f"tool denominators, team AB {tab_:.0f} / IP {tip_:.0f}", tool, tab_, tip_),
                (f"SD x12 2023-26 + team AB {tab_:.0f} / IP {tip_:.0f}", sd12_23_26, tab_, tip_)]
    for lab, d, tab_v, tip_v in variants:
        alt = V.value_sgp(pb, pp, d, base, avg_weight="ab", team_ab=tab_v, team_ip=tip_v)
        m = ref[["player_id", "side", "player_name", "dollars"]].merge(
            alt[["player_id", "side", "dollars"]], on=["player_id", "side"], suffixes=("_ref", "_alt"))
        top = m[(m.dollars_ref > 0) | (m.dollars_alt > 0)]
        diff = top.dollars_alt - top.dollars_ref
        rows.append({"denominators": lab, "players": len(top),
                     "spearman_vs_tool": spearmanr(top.dollars_ref, top.dollars_alt)[0],
                     "mean_abs_change_$": diff.abs().mean(),
                     "players_moving_$3+": int((diff.abs() >= 3).sum()),
                     "max_change_$": diff.abs().max()})
        t = top.assign(change=diff).sort_values("change")
        for _, r in pd.concat([t.head(4), t.tail(4)]).iterrows():
            movers.append({"denominators": lab, "player": r.player_name, "side": r.side,
                           "tool_$": r.dollars_ref, "alt_$": r.dollars_alt, "change": r.change})
    emit("T1_4_value_sensitivity", pd.DataFrame(rows),
         "How much preseason dollar values move under alternative denominators (draft-day projections)")
    emit("T1_5_biggest_movers", pd.DataFrame(movers), "Largest movers under alternative denominators")

    # thresholds
    est_tbl = ctx["team_est"].copy()
    est_tbl["AB_vs_4200"] = est_tbl["est_AB"] / 4200
    est_tbl["IP_vs_900"] = est_tbl["est_IP"] / 900
    est_tbl = est_tbl.sort_values("est_IP").round({"est_AB": 0, "est_IP": 0, "AB_vs_4200": 2, "IP_vs_900": 2})
    emit("T1_6_thresholds", est_tbl.reset_index(), "Estimated 2026 team AB and IP vs the 4,200 AB / 900 IP minimums",
         "Estimated from each team's HR/R/RBI and K/W totals divided by the per-AB and per-IP rates of "
         "rostered-calibre players. Indicative only (no team AB/IP in the standings data). League totals: "
         f"~{est_tbl.est_AB.sum():.0f} AB and ~{est_tbl.est_IP.sum():.0f} IP. The live code assumes "
         "TEAM_AB_FULL = 5,500 and TEAM_IP_FULL = 1,440.", floatfmt="g")
    ctx["den"] = {"pooled26": pooled26, "sd12_23_26": sd12_23_26}


# ===========================================================================
# Q2: split, replacement, scarcity, volatility, accuracy
# ===========================================================================

def metrics(df, pred, target):
    x, y = df[pred].values, df[target].values
    out = {"n": len(df), "spearman": spearmanr(x, y)[0] if np.std(x) > 0 else np.nan,
           "pearson": pearsonr(x, y)[0] if np.std(x) > 0 else np.nan,
           "MAE_$": np.mean(np.abs(x - y)), "RMSE_$": np.sqrt(np.mean((x - y) ** 2))}
    k = 50
    if np.std(x) > 0:
        top_p = set(df.nlargest(k, pred).index)
        top_t = set(df.nlargest(k, target).index)
        out["top50_overlap"] = len(top_p & top_t) / k
    return out


def q2(ctx, M):
    U = M[M["in_universe"]].copy()
    D = M[M["drafted"]].copy()
    ab, ap = ctx["ab"], ctx["ap"]
    tool = ctx["P"]["denoms"]
    rbase = ctx["rbase"]
    pb, pp, base = ctx["pb"], ctx["pp"], ctx["P"]["baselines"]
    est = ctx["team_est"]

    # ---- hitter / pitcher split
    rows = []
    rb = V.sgp_batting(ab, tool, rbase)["total_sgp"]
    rp = V.sgp_pitching(ap, tool, rbase)["total_sgp"]
    pbs = V.sgp_batting(pb, tool, base)["total_sgp"]
    pps = V.sgp_pitching(pp, tool, base)["total_sgp"]
    rows.append({"source": "Tool assumption", "hitter_share": 0.67})
    rows.append({"source": "Implied by preseason projections (SGP, team IP 1440)",
                 "hitter_share": V.implied_hit_share(pbs, pps)})
    rows.append({"source": "Implied by 2026 actuals (SGP, team IP 1440)", "hitter_share": V.implied_hit_share(rb, rp)})
    ip_est = est["est_IP"].mean()
    ab_est = est["est_AB"].mean()
    rb2 = V.sgp_batting(ab, tool, rbase, team_ab=ab_est)["total_sgp"]
    rp2 = V.sgp_pitching(ap, tool, rbase, team_ip=ip_est)["total_sgp"]
    rows.append({"source": f"Implied by 2026 actuals (SGP, estimated team AB {ab_est:.0f} / IP {ip_est:.0f})",
                 "hitter_share": V.implied_hit_share(rb2, rp2)})
    rs = M.dropna(subset=["real_spg_pts"])
    hit_spg = rs[(rs.side == "batting")]["real_spg_dollar"].sum()
    pit_spg = rs[(rs.side == "pitching")]["real_spg_dollar"].sum()
    rows.append({"source": "Implied by 2026 actuals (standings points gained vs 2026 standings)",
                 "hitter_share": hit_spg / (hit_spg + pit_spg)})
    ps_ = M[["side", "spg"]]
    rows.append({"source": "Implied by preseason projections (SPG vs 2024-25 standings)",
                 "hitter_share": ps_[ps_.side == "batting"]["spg"].sum() / ps_["spg"].sum()})
    d25 = I.load_draft_2025()
    rows.append({"source": "AYRL 2025 auction spend (224 recorded picks)",
                 "hitter_share": d25[d25.side == "batting"]["price"].sum() / d25["price"].sum()})
    final_pts = ctx["st"][2026]
    rows.append({"source": "2026 final standings: batting points share (always 50% by construction)",
                 "hitter_share": final_pts["batting_pts"].sum() / final_pts["total_pts"].sum()})
    emit("T2_1_split", pd.DataFrame(rows), "Hitter share of auction dollars: assumed vs implied",
         "Implied share = $1 per roster spot plus discretionary dollars in proportion to above-replacement "
         "value, with one price per standings point across both pools.", floatfmt=".3f")

    # ---- realized value distribution
    rows = []
    for lab, df in [("All eligible players", M), ("Drafted players", D)]:
        for side in ("batting", "pitching"):
            s = df[df.side == side]
            rows.append({"group": lab, "side": side, "players": len(s),
                         "preseason_tool_$": s["tool_final"].sum(),
                         "realized_$ (clipped)": s["real_sgp_dollar"].sum(),
                         "realized_$ (raw, negatives kept)": s["real_raw"].sum() if lab == "Drafted players" else np.nan,
                         "realized_SPG_$": s["real_spg_dollar"].sum()})
    emit("T2_2_value_totals", pd.DataFrame(rows), "Where value went in 2026 (sums of dollars)",
         "Realized $ uses the live method on actual 2026 stats (tool denominators, 67/33 split). "
         "Drafted players kept 'raw' value even after being dropped or traded.", floatfmt=".0f")

    # ---- accuracy of preseason values
    preds = ["tool_final", "tool_novol", "tool_base", "tool_abfix"]
    rows = []
    for lab, df in [("Universe", U), ("Drafted", D)]:
        for target in ("real_sgp_dollar", "real_raw", "real_spg_dollar"):
            for p in preds:
                r = {"sample": lab, "target": target, "predictor": p}
                r.update(metrics(df, p, target))
                rows.append(r)
    emit("T2_3_tool_accuracy", pd.DataFrame(rows),
         "Tool preseason values vs realized 2026 value",
         "tool_final = draft-day cheat sheet value; tool_novol = before volatility discount; tool_base = "
         "before scarcity and volatility; tool_abfix = live code today (AVG weighted by AB). Universe = "
         f"{len(U)} players valued > $0 preseason, drafted, or worth > $0 in 2026. Drafted = {len(D)}.",
         floatfmt=".3f")

    # by preseason tier: calibration of size
    U2 = U.copy()
    U2["tier"] = pd.cut(U2["tool_final"], [-0.1, 0.5, 5, 10, 20, 30, 60],
                        labels=["$0 (undrafted by tool)", "$1-5", "$6-10", "$11-20", "$21-30", "$31+"])
    tier = U2.groupby(["side", "tier"], observed=True).agg(
        players=("tool_final", "size"), mean_tool=("tool_final", "mean"),
        mean_realized=("real_sgp_dollar", "mean"), mean_realized_raw=("real_raw", "mean"),
        share_lost_value=("real_sgp_dollar", lambda s: (s == 0).mean())).reset_index()
    tier["realized_over_tool"] = tier["mean_realized"] / tier["mean_tool"].replace(0, np.nan)
    emit("T2_4_tiers", tier, "Calibration by preseason price tier: did $30 players return $30?",
         "share_lost_value = fraction of the tier worth $0 (below replacement) in 2026.")

    # regression of realized on preseason value: slope < 1 means the value spread is too wide
    rows = []
    for lab, df in [("Universe", U), ("Drafted", D)]:
        for side in ("batting", "pitching", "both"):
            d = df if side == "both" else df[df.side == side]
            for tgt in ("real_sgp_dollar", "real_raw"):
                b, a = np.polyfit(d["tool_final"], d[tgt], 1)
                rows.append({"sample": lab, "side": side, "target": tgt, "n": len(d),
                             "slope": b, "intercept": a})
    emit("T2_4b_shrinkage", pd.DataFrame(rows),
         "Realized = intercept + slope x preseason value (OLS). Slope well below 1 means stars were overvalued "
         "and cheap players undervalued relative to what they returned",
         "In-sample, one season. Some shrinkage is expected for any projection-based value (regression to the mean).",
         floatfmt=".2f")

    # ---- volatility discount
    V_ = U[(U.tool_novol >= 10)].copy()
    V_["discount"] = V_["tool_novol"] - V_["tool_final"]
    V_["resid_novol"] = V_["real_sgp_dollar"] - V_["tool_novol"]
    g = V_.groupby("consensus_grade").agg(players=("discount", "size"), mean_discount=("discount", "mean"),
                                          mean_novol=("tool_novol", "mean"),
                                          mean_realized=("real_sgp_dollar", "mean"),
                                          mean_resid_vs_novol=("resid_novol", "mean"),
                                          mean_abs_resid=("resid_novol", lambda s: s.abs().mean())).reset_index()
    emit("T2_5_volatility_by_grade", g,
         "Volatility discount: did low-consensus (grade D) players underperform? (players valued $10+ before discount)",
         "If the discount were helping, grade C/D players would show more negative residuals than grade A/B.")
    r = spearmanr(V_["discount"] / V_["tool_novol"], V_["resid_novol"] / V_["tool_novol"])
    ctx["vol_corr"] = (r[0], r[1], len(V_))

    # ---- scarcity: positional replacement on realized values
    pos_rows = []
    pos = M[M.side == "batting"].copy()
    pos["prim"] = pos["position"].fillna("").str.split("/").str[0].replace(
        {"LF": "OF", "CF": "OF", "RF": "OF", "UT": "DH"})
    for p_ in ["C", "1B", "2B", "3B", "SS", "OF", "DH"]:
        s = pos[pos.prim == p_]
        sd = s[s.tool_final > 0]
        pos_rows.append({"primary_pos": p_, "tool_multiplier": {"C": 1.15, "SS": 1.05, "2B": 1.02, "3B": 1.0,
                                                                 "1B": 0.98, "OF": 1.0, "DH": 0.95}[p_],
                         "players_valued_preseason": len(sd),
                         "mean_tool_final": sd["tool_final"].mean(),
                         "mean_tool_base": sd["tool_base"].mean(),
                         "mean_realized": sd["real_sgp_dollar"].mean(),
                         "realized_over_base": sd["real_sgp_dollar"].sum() / max(sd["tool_base"].sum(), 1),
                         "realized_over_final": sd["real_sgp_dollar"].sum() / max(sd["tool_final"].sum(), 1)})
    emit("T2_6_scarcity", pd.DataFrame(pos_rows), "Positional scarcity: realized value relative to preseason value by primary position",
         "realized_over_base > realized_over_final for a position means the multiplier moved values away from what "
         "the position delivered. Catchers are the test case.", floatfmt=".2f")

    # positional replacement levels (realized): value of the Nth best at each slot
    act = ab.merge(pos[["player_id", "prim"]].drop_duplicates("player_id"), on="player_id", how="left")
    act["sgp"] = V.sgp_batting(act, tool, rbase)["total_sgp"]
    rate, repl = V.dollars_per_unit(act["sgp"], I.BUDGET * I.N_TEAMS * 0.67, NB)
    rows = []
    for p_, n in [("C", 12), ("1B", 12), ("2B", 12), ("3B", 12), ("SS", 12), ("OF", 60)]:
        s = act[act.prim == p_]["sgp"].sort_values(ascending=False)
        if len(s) > n:
            rows.append({"position": p_, "slot_rank": n, "sgp_at_slot": s.iloc[n - 1],
                         "pool_replacement_sgp": repl,
                         "positional_premium_$": (repl - s.iloc[n - 1]) * rate if s.iloc[n - 1] < repl else 0.0})
    emit("T2_7_positional_replacement", pd.DataFrame(rows),
         "Realized 2026: SGP of the last starter at each position vs the pool-wide replacement level",
         "Positional premium = dollars a team must add to every starter at that position when the last "
         "starter is below the pool replacement level (an additive adjustment, not a multiplier). Positions "
         "from the preseason primary position; multi-position eligibility is ignored, so 2B/SS/3B are understated.")

    # pitcher roles
    pr = M[(M.side == "pitching") & (M.tool_final > 0)].copy()
    pr["role"] = np.where(pr["proj_sv"].fillna(0) >= 15, "closer (proj 15+ SV)",
                          np.where(pr["tool_final"] >= 20, "SP valued $20+",
                                   np.where(pr["tool_final"] >= 10, "SP/RP valued $10-19", "SP/RP valued $1-9")))
    g = pr.groupby("role").agg(players=("tool_final", "size"), mean_tool=("tool_final", "mean"),
                               mean_realized=("real_sgp_dollar", "mean"),
                               share_worth_0=("real_sgp_dollar", lambda s: (s == 0).mean())).reset_index()
    g["realized_over_tool"] = g["mean_realized"] / g["mean_tool"]
    src = M[M.real_sgp_dollar > 0].assign(drafted_=lambda d: d.drafted_by.notna())
    g2 = src.groupby(["side", "drafted_"]).agg(players=("real_sgp_dollar", "size"),
                                               realized_=("real_sgp_dollar", "sum")).reset_index()
    g2["share_of_side"] = g2["realized_"] / g2.groupby("side")["realized_"].transform("sum")
    emit("T2_9_pitcher_roles", g, "Pitchers by role: preseason value vs realized (players valued > $0)")
    emit("T2_10_value_source", g2, "Realized value by whether the player was drafted in the AYRL auction",
         "Players worth > $0 in 2026 only. Undrafted value was available on waivers during the season.")

    # replacement level check
    rows = []
    for side, df_act, df_pre, n, col in [("batting", ab, pb, NB, "pa"), ("pitching", ap, pp, NP, "ip")]:
        real_s = (V.sgp_batting(df_act, tool, rbase) if side == "batting" else V.sgp_pitching(df_act, tool, rbase))["total_sgp"].sort_values(ascending=False).values
        pre_s = (V.sgp_batting(df_pre, tool, base, avg_weight="pa") if side == "batting" else V.sgp_pitching(df_pre, tool, base))["total_sgp"].sort_values(ascending=False).values
        for k in (int(n * 0.75), n, int(n * 1.25), int(n * 1.5)):
            rows.append({"side": side, "rank": k, "preseason_projected_sgp": pre_s[k], "realized_sgp": real_s[k]})
    emit("T2_8_replacement", pd.DataFrame(rows), "SGP at and around the replacement rank, projected vs realized")


# ===========================================================================
# Q3: market
# ===========================================================================

def q3(ctx, M):
    d25 = I.load_draft_2025()
    # data quality
    team = d25.groupby("team").agg(picks=("price", "size"), spent=("price", "sum"),
                                   hitters=("side", lambda s: (s == "batting").sum()),
                                   pitchers=("side", lambda s: (s == "pitching").sum())).reset_index()
    team["missing_picks"] = 23 - team["picks"]
    team["over_260"] = team["spent"] > 260
    emit("T3_1_2025_data_quality", team.sort_values("picks"), "2025 auction log completeness",
         f"Recorded: {len(d25)} of {13 * 23} picks, ${d25.price.sum()} of ${13 * 260}.")

    # 2025 prices vs 2026 draft-day values (proxy for 2025 preseason values)
    pre = M[M["tool_final"].notna()][["k", "side", "tool_final", "mkt_cheatsheet", "proj_sv", "adp"]]
    m = d25.merge(pre.drop_duplicates(["k", "side"]), on=["k", "side"], how="left")
    m["tool_final"] = m["tool_final"].fillna(0)
    m["closer"] = (m["side"] == "pitching") & (m["proj_sv"].fillna(0) >= 15)
    ctx["m25"] = m
    m["tier"] = pd.cut(m["price"], [0, 2, 5, 10, 20, 30, 60], labels=["$1-2", "$3-5", "$6-10", "$11-20", "$21-30", "$31+"])
    t = m.groupby(["side", "tier"], observed=True).agg(picks=("price", "size"), mean_price=("price", "mean"),
                                                        mean_2026_tool_value=("tool_final", "mean"),
                                                        share_valued_0=("tool_final", lambda s: (s == 0).mean())).reset_index()
    emit("T3_2_2025_price_tiers", t, "2025 prices vs the same players' 2026 draft-day tool values (proxy; one year apart)",
         "No 2025 projections exist in the repo, so 2026 draft-day values stand in for 2025 preseason values. "
         "Players who declined or left an eligible team show as $0.")

    # top-end inflation: rank-matched comparison of price curve vs value curve
    rows = []
    v26 = M[(M.tool_final > 0)]
    for side, n_spots in (("batting", 13 * 14), ("pitching", 13 * 9)):
        prices = d25[d25.side == side]["price"].sort_values(ascending=False).values
        vals = v26[v26.side == side]["tool_final"].sort_values(ascending=False).values * (13 * 260) / (12 * 260)
        mk = M[(M.side == side)]["mkt_cheatsheet"].sort_values(ascending=False).values * (13 * 260) / (12 * 260)
        for lo, hi in ((0, 5), (5, 15), (15, 30), (30, 60), (60, 100)):
            if hi <= len(prices):
                rows.append({"side": side, "rank_range": f"{lo + 1}-{hi}",
                             "mean_2025_price": prices[lo:hi].mean(),
                             "tool_value_same_rank_(13-team scaled)": vals[lo:hi].mean(),
                             "nfbc_mkt_same_rank_(scaled)": mk[lo:hi].mean(),
                             "price_over_tool": prices[lo:hi].mean() / vals[lo:hi].mean()})
    emit("T3_3_rank_curve", pd.DataFrame(rows), "Price curve vs value curve, matched by rank (2025 prices; tool values scaled to a 13-team pool)",
         "Rank-matching compares the shape of the curves without needing the same players in both years. "
         "The 2025 tail is incomplete (75 picks missing), so ranks below ~100 hitters / ~60 pitchers are not comparable.")

    # closers
    p25 = m[m.side == "pitching"]
    rows = [{"group": "closers (2026 proj SV >= 15)", "picks": int(p25.closer.sum()),
             "mean_price": p25[p25.closer]["price"].mean(), "mean_2026_tool_value": p25[p25.closer]["tool_final"].mean()},
            {"group": "other pitchers", "picks": int((~p25.closer).sum()),
             "mean_price": p25[~p25.closer]["price"].mean(), "mean_2026_tool_value": p25[~p25.closer]["tool_final"].mean()}]
    emit("T3_4_closers_2025", pd.DataFrame(rows), "2025 closer prices vs other pitchers (closer role from 2026 projections)")

    # 2026 logged picks
    log = I.load_draft_2026_log()
    pre_k = M.drop_duplicates(["k", "side"]).set_index(["k", "side"])
    rows = []
    for _, r in log.iterrows():
        key = (r.k, r.side)
        x = pre_k.loc[key] if key in pre_k.index else None
        rost = ctx["rost"]
        cbs_team = rost[(rost.k == r.k) & (rost.side == r.side)]["team"]
        rows.append({"player": r.player_name, "side": r.side, "price": r.price,
                     "tool_final": x["tool_final"] if x is not None else np.nan,
                     "tool_forecast": x["tool_forecast"] if x is not None else np.nan,
                     "nfbc_mkt": x["mkt_cheatsheet"] if x is not None else np.nan,
                     "realized_$": x["real_sgp_dollar"] if x is not None else np.nan,
                     "logged_team": r.team, "cbs_team": cbs_team.iloc[0] if len(cbs_team) else ""})
    L = pd.DataFrame(rows)
    emit("T3_5_2026_logged_picks", L, "The 12 logged 2026 picks: price vs tool value, tool price forecast, NFBC market $, realized value",
         "5 of the 7 non-Trade Winds picks carry a different team in the log than on CBS and final rosters "
         "(including 'White Knights', a team that left after 2025). Prices are probably right; teams are not.")
    s = []
    for c in ("tool_final", "tool_forecast", "nfbc_mkt"):
        s.append({"price_predictor": c, "mean_price": L.price.mean(), "mean_predicted": L[c].mean(),
                  "mean_price_over_pred": (L.price / L[c]).mean(), "MAE_$": (L.price - L[c]).abs().mean()})
    emit("T3_6_2026_price_forecast", pd.DataFrame(s), "How well did each number predict the 12 logged 2026 prices?")

    # did the stars return their price? (top preseason players, realized vs paid)
    top = M[(M.tool_final >= 25)].sort_values("tool_final", ascending=False)
    top = top[["player_name", "side", "tool_final", "mkt_cheatsheet", "tool_forecast", "real_sgp_dollar", "real_raw", "drafted_by"]]
    top = top.merge(L[["player", "price"]].assign(k=L.player.map(I.norm)), left_on=top.player_name.map(I.norm),
                    right_on="k", how="left").drop(columns=["k", "player", "key_0"], errors="ignore")
    emit("T3_7_stars", top, "Players valued $25+ on draft day: value, market, forecast price, realized")

    # tool vs market disagreements
    U = M[M.in_universe & (M.mkt_cheatsheet > 0) & (M.tool_final > 0)].copy()
    U["gap"] = U["tool_final"] - U["mkt_cheatsheet"]
    U["group"] = pd.cut(U["gap"], [-100, -5, -1.5, 1.5, 5, 100],
                        labels=["market >= $5 higher", "market $2-4 higher", "agree (within $1)",
                                "tool $2-4 higher", "tool >= $5 higher"])
    g = U.groupby(["group"], observed=True).agg(players=("gap", "size"), mean_tool=("tool_final", "mean"),
                                               mean_market=("mkt_cheatsheet", "mean"),
                                               mean_realized=("real_sgp_dollar", "mean")).reset_index()
    g["realized_minus_tool"] = g["mean_realized"] - g["mean_tool"]
    g["realized_minus_market"] = g["mean_realized"] - g["mean_market"]
    emit("T3_8_tool_vs_market", g, "When the tool and the NFBC market disagreed, who was closer?")
    gs = U.groupby("side").apply(lambda d: pd.Series({
        "tool_higher_by_2+": int((d.gap >= 2).sum()),
        "tool_higher: realized_minus_tool": (d[d.gap >= 2]["real_sgp_dollar"] - d[d.gap >= 2]["tool_final"]).mean(),
        "tool_higher: realized_minus_market": (d[d.gap >= 2]["real_sgp_dollar"] - d[d.gap >= 2]["mkt_cheatsheet"]).mean(),
        "market_higher_by_2+": int((d.gap <= -2).sum()),
        "market_higher: realized_minus_tool": (d[d.gap <= -2]["real_sgp_dollar"] - d[d.gap <= -2]["tool_final"]).mean(),
        "market_higher: realized_minus_market": (d[d.gap <= -2]["real_sgp_dollar"] - d[d.gap <= -2]["mkt_cheatsheet"]).mean()})).reset_index()
    emit("T3_9_tool_vs_market_by_side", gs, "Same comparison by side (disagreements of $2 or more)",
         f"Largest single disagreement on draft day: ${U.gap.abs().max():.0f}. The tool and the NFBC-based market $ "
         "were nearly the same list.")

    # calibration curve check (draft-day forecast = slope * value + intercept)
    cs = M[(M.tool_final > 0)]
    rows = []
    for side in ("batting", "pitching"):
        s = cs[cs.side == side]
        b = np.polyfit(s.tool_final, s.tool_forecast, 1)
        rows.append({"side": side, "implied_slope": b[0], "implied_intercept": b[1],
                     "forecast_total_$": s.tool_forecast.sum(), "value_total_$": s.tool_final.sum()})
    emit("T3_10_forecast_curve", pd.DataFrame(rows), "The draft-day price forecast curve (fitted on 2025 prices vs 2026 values)",
         f"The forecast sums to ${cs.tool_forecast.sum():.0f} across valued players against a ${12 * 260} budget: "
         "it cannot be a price forecast for the whole room.")


# ===========================================================================
# Q4: team-level draft evaluation
# ===========================================================================

def q4(ctx, M):
    rost = ctx["rost"]
    st = ctx["st"][2026]
    ab, ap = ctx["ab"], ctx["ap"]
    A_b = ab.assign(k=ab.k_name).drop_duplicates(["k"])
    A_p = ap.assign(k=ap.k_name).drop_duplicates(["k"])
    totals = {}
    for team, g in rost.groupby("team"):
        hb = A_b[A_b.k.isin(g[g.side == "batting"].k)]
        hp = A_p[A_p.k.isin(g[g.side == "pitching"].k)]
        abs_ = hb["ab"].sum()
        ip = hp["ip"].sum()
        totals[team] = {"hr": hb.hr.sum(), "r": hb.r.sum(), "rbi": hb.rbi.sum(), "sb": hb.sb.sum(),
                        "avg": hb.h.sum() / abs_, "w": hp.w.sum(), "k": hp.k.sum(), "sv": hp.sv.sum(),
                        "era": 9 * hp.er.sum() / ip, "whip": (hp.h.sum() + hp.bb.sum()) / ip,
                        "AB": abs_, "IP": ip}
    T = pd.DataFrame(totals).T
    pts = V.roto_points(T)
    Mt = M[M.drafted].groupby("drafted_by").agg(
        picks=("tool_final", "size"), preseason_tool_=("tool_final", "sum"),
        preseason_nfbc_mkt=("mkt_cheatsheet", "sum"), realized_=("real_sgp_dollar", "sum"),
        realized_raw=("real_raw", "sum"), realized_spg_=("real_spg_dollar", "sum"))
    out = Mt.join(pts[["total_pts", "batting_pts", "pitching_pts"]].add_prefix("draft_only_"))
    out = out.join(st[["total_pts", "batting_pts", "pitching_pts", "rank"]].add_prefix("final_"))
    out["reconstructed"] = rost.groupby("team")["source"].apply(lambda s: (s == "reconstructed").mean() > 0.5)
    # in-season moves
    txn = I.load_transactions()
    adds = {}
    for t in txn:
        for p in t["players"]:
            if p["action_type"] in ("Add", "Trade"):
                adds[t["team"]] = adds.get(t["team"], 0) + 1
    out["adds_and_trades_in"] = pd.Series(adds)
    fit = np.polyfit(out["draft_only_total_pts"], out["final_total_pts"], 1)
    out["final_minus_fit_from_draft"] = out["final_total_pts"] - np.polyval(fit, out["draft_only_total_pts"])
    out = out.sort_values("final_total_pts", ascending=False)
    out.index.name = "team"
    emit("T4_1_team_draft", out.reset_index(), "2026 drafts: value drafted, standings the draft alone would have produced, final standings",
         "draft_only = roto points from the full-season stats of each team's 23 drafted players (kept all year, "
         "no moves). Big Reds Roids' draft is reconstructed (22 of 23 picks). Prices are unknown, so value is "
         "per $260 spent by every team.", floatfmt=".1f")
    rows = []
    for c in ["preseason_tool_", "preseason_nfbc_mkt", "realized_", "realized_raw", "draft_only_total_pts"]:
        x = out[c].values
        y = out["final_total_pts"].values
        r = pearsonr(x, y)[0]
        rows.append({"draft measure": c, "pearson_r_with_final_pts": r, "R2": r ** 2,
                     "spearman_with_final_pts": spearmanr(x, y)[0]})
    pb_ = pearsonr(out["draft_only_batting_pts"], out["final_batting_pts"])[0]
    pp_ = pearsonr(out["draft_only_pitching_pts"], out["final_pitching_pts"])[0]
    rows.append({"draft measure": "draft_only batting pts vs final batting pts", "pearson_r_with_final_pts": pb_, "R2": pb_ ** 2,
                 "spearman_with_final_pts": spearmanr(out["draft_only_batting_pts"], out["final_batting_pts"])[0]})
    rows.append({"draft measure": "draft_only pitching pts vs final pitching pts", "pearson_r_with_final_pts": pp_, "R2": pp_ ** 2,
                 "spearman_with_final_pts": spearmanr(out["draft_only_pitching_pts"], out["final_pitching_pts"])[0]})
    emit("T4_2_draft_vs_final", pd.DataFrame(rows), "How much of the final standings the draft explains (12 teams)",
         "With 12 teams, an r of 0.58 is needed for p < 0.05; treat R2 as a rough share.", floatfmt=".3f")
    ctx["T4"] = out

    # Trade Winds draft detail
    tw = M[M.drafted_by == "Trade Winds"][["player_name", "side", "tool_final", "mkt_cheatsheet", "real_sgp_dollar", "real_raw"]]
    tw = tw.sort_values("tool_final", ascending=False)
    log = I.load_draft_2026_log()
    tw = tw.merge(log[["k", "price"]], left_on=tw.player_name.map(I.norm), right_on="k", how="left").drop(columns=["k", "key_0"], errors="ignore")
    emit("T4_3_trade_winds", tw, "Trade Winds' 2026 draft, player by player")


# ===========================================================================
# Q5: method comparison
# ===========================================================================

def q5(ctx, M):
    U = M[M["in_universe"]].copy()
    D = M[M["drafted"]].copy()
    preds = {"tool_final": "Tool (draft-day, as used)", "tool_abfix": "Tool, live code (AVG by AB)",
             "sgp_newden": "SGP, recommended denominators", "sgp_joint": "SGP, implied split",
             "zscore": "z-score", "spg": "Standings points gained (vs 2024-25 tables)",
             "mkt_cheatsheet": "NFBC ADP market $", "tool_forecast": "Tool price forecast",
             "naive_pt": "Naive: playing time only"}
    rows = []
    for lab, df in [("Universe", U), ("Drafted", D)]:
        for target in ("real_sgp_dollar", "real_spg_dollar", "real_raw"):
            for p, name in preds.items():
                r = {"sample": lab, "target": target, "method": name}
                r.update(metrics(df, p, target))
                rows.append(r)
            const = df[target].mean()
            rows.append({"sample": lab, "target": target, "method": "Naive: everyone at the mean",
                         "n": len(df), "MAE_$": np.mean(np.abs(df[target] - const)),
                         "RMSE_$": np.sqrt(np.mean((df[target] - const) ** 2))})
    R = pd.DataFrame(rows)
    emit("T5_1_methods", R, "Predicting realized 2026 value: tool vs alternatives",
         "real_sgp_dollar = realized value by the live method; real_spg_dollar = realized standings points "
         "gained against the actual 2026 standings (method-neutral check); real_raw = live method with negative "
         "values kept for busts.", floatfmt=".3f")
    # by side, universe, SPG target
    rows = []
    for side in ("batting", "pitching"):
        s = U[U.side == side]
        for p, name in preds.items():
            r = {"side": side, "method": name}
            r.update({k: v for k, v in metrics(s, p, "real_spg_dollar").items() if k in ("n", "spearman", "MAE_$")})
            r["spearman_vs_sgp_target"] = spearmanr(s[p], s["real_sgp_dollar"])[0]
            rows.append(r)
    emit("T5_2_methods_by_side", pd.DataFrame(rows), "Rank accuracy by side (universe)", floatfmt=".3f")

    # bootstrap differences vs tool_final
    rows = []
    idx = np.arange(len(U))
    Ux = U.reset_index(drop=True)
    for p, name in preds.items():
        if p == "tool_final":
            continue
        for target in ("real_sgp_dollar", "real_spg_dollar"):
            diffs, mae_d = [], []
            for _ in range(1000):
                b = RNG.choice(idx, len(idx))
                s = Ux.iloc[b]
                diffs.append(spearmanr(s[p], s[target])[0] - spearmanr(s["tool_final"], s[target])[0])
                mae_d.append(np.mean(np.abs(s[p] - s[target])) - np.mean(np.abs(s["tool_final"] - s[target])))
            rows.append({"method": name, "target": target,
                         "spearman_minus_tool": np.mean(diffs), "ci_low": np.percentile(diffs, 2.5),
                         "ci_high": np.percentile(diffs, 97.5),
                         "MAE_minus_tool_$": np.mean(mae_d), "mae_ci_low": np.percentile(mae_d, 2.5),
                         "mae_ci_high": np.percentile(mae_d, 97.5)})
    emit("T5_3_bootstrap", pd.DataFrame(rows), "Bootstrap (1,000 resamples of the universe): difference from the tool",
         "Positive spearman_minus_tool and negative MAE_minus_tool favour the alternative. A 95% interval "
         "that spans 0 means no detectable difference in one season.", floatfmt=".3f")


# ===========================================================================
# Q6: data checks behind the code-level findings
# ===========================================================================

def q6(ctx, M):
    pb = ctx["pb"]
    ratio = pb["ab_raw"] / pb["pa"]
    rows = [
        {"check": "Preseason hitters whose AB/PA ratio is outside 0.80-0.95 (AB not rescaled with PA)",
         "value": int(((ratio < 0.8) | (ratio > 0.95)).sum()), "of": len(pb)},
        {"check": "  of those, valued > $0 on draft day",
         "value": int((((ratio < 0.8) | (ratio > 0.95)) & pb.player_id.isin(M[M.tool_final > 0].player_id)).sum()),
         "of": int((M.tool_final > 0).sum())},
        {"check": "2026 picks recorded in draft_2026.json", "value": len(I.load_draft_2026_log()), "of": 276},
        {"check": "2026 logged picks whose team disagrees with CBS/final rosters", "value": 5, "of": 12},
        {"check": "2026 CBS draft page: teams shown with empty rosters", "value": 3, "of": 12},
        {"check": "Drafted players not matched to a projection or 2026 stat line",
         "value": len(ctx["unmatched_drafted"]), "of": len(ctx["rost"])},
        {"check": "2025 auction picks recorded", "value": len(I.load_draft_2025()), "of": 13 * 23},
    ]
    emit("T6_1_data_checks", pd.DataFrame(rows), "Data checks")
    um = ctx["unmatched_drafted"][["team", "player_name", "side", "source"]]
    emit("T6_2_unmatched", um, "Drafted players with no projection and no 2026 line (treated as zero production)")


def main():
    if "--rebuild" in sys.argv:
        I.build_snapshot(force=True)
    ctx = build_context()
    M = build_player_table(ctx)
    q1(ctx, M)
    q2(ctx, M)
    q3(ctx, M)
    q4(ctx, M)
    q5(ctx, M)
    q6(ctx, M)
    r, p, n = ctx["vol_corr"]
    MD.append(f"\nVolatility check: Spearman between discount % and residual % (n={n}): r={r:.3f}, p={p:.3f}\n")
    MD.append(f"\nRealized rate baselines: {ctx['rbase']}\n")
    MD.append(f"\nRecommended denominators for 2027 (SD x 12-team gap, 2023-2026): "
              f"{ {k: round(v, 4) for k, v in ctx['den']['sd12_23_26'].items()} }\n")
    (HERE / "tables.md").write_text("# 2026 valuation audit: generated tables\n\nGenerated by run_audit.py.\n\n" + "\n".join(MD))
    print(f"wrote {len(list(TABLES.glob('*.csv')))} tables to {TABLES} and tables.md")


if __name__ == "__main__":
    main()
