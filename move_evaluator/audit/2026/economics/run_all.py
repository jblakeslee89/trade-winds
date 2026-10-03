"""
Entry script for the 2026 economics audit. Regenerates every table in
tables/ (CSV + Markdown) and tables/key_numbers.json.

    /opt/anaconda3/bin/python3 move_evaluator/audit/2026/economics/run_all.py

Inputs (read-only): data/league_history/*, data/faab_market/*,
data/actuals/*, inputs/nfbc_adp/* (copied from the main checkout, where
the files are untracked), the production pickles in the main checkout's
models/ (optional), and cached MLB game logs in cache/ (fetched from
statsapi.mlb.com on first run if missing).
"""
from __future__ import annotations

import json
import math
import pickle
import warnings
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import GradientBoostingRegressor, HistGradientBoostingRegressor
from sklearn.linear_model import QuantileRegressor
from sklearn.metrics import roc_auc_score, mean_pinball_loss

from common import (AUDIT_DIR, DATA_DIR, ME_DIR, MODEL_CUTOFF, SEASON_END, TABLE_DIR,
                    attach_adp, attach_awb, build_adds, gamelog, load_txns, mlbam_ids,
                    norm_name, parse_dt, parse_eff, sgp_of, sum_window, tenure_end,
                    write_table)
import bid_model as BM
import clearing_price as CP

warnings.filterwarnings("ignore")
KEY: dict = {}
PROD_MODELS = ME_DIR.parents[3] / "move_evaluator" / "models" if "worktrees" in str(ME_DIR) \
    else ME_DIR / "models"


# ===========================================================================
# Q1 / Q2: bid prediction backtests
# ===========================================================================

def fit_gbm(tr):
    teams = sorted(tr["team"].dropna().unique())
    X = BM._build_feature_matrix(tr, teams)
    m = GradientBoostingRegressor(n_estimators=200, max_depth=4, learning_rate=0.08,
                                  subsample=0.8, min_samples_leaf=3, random_state=42)
    m.fit(X.values, tr["units_bid"].clip(1, 100).values)
    return m, teams, list(X.columns)


def pred_gbm(model, te):
    m, teams, cols = model
    X = BM._build_feature_matrix(te, teams)
    for c in cols:
        if c not in X:
            X[c] = 0
    p = m.predict(X[cols].values)
    # Unseen teams fall back to the module heuristic (5 units when no UV)
    unseen = ~te["team"].isin(teams).values
    p[unseen] = 5.0
    return np.clip(p, 1, 100)


def _budget(team, dt, year, cache={}):
    from common import _units_remaining_at_date
    if year not in cache:
        cache[year] = load_txns(year)
    return _units_remaining_at_date(team, dt, cache[year], year=year)


def gbm_market(model, te):
    """Ex-ante market view from the per-team GBM: predict every team active
    that season (each at its own replayed budget, capped at that budget as
    BidModel.predict does) and take the max and the median."""
    mx, md = [], []
    for _, r in te.iterrows():
        teams = sorted({t["team"] for t in load_txns(int(r["year"]))})
        rows = []
        for t in teams:
            rr = r.copy()
            rr["team"] = t
            rr["units_remaining"] = _budget(t, r["dt"], int(r["year"]))
            rows.append(rr)
        f = pd.DataFrame(rows)
        p = pred_gbm(model, f)
        cap = f["units_remaining"].fillna(100).clip(lower=0).values
        p = np.minimum(p, np.maximum(cap, 0))
        mx.append(max(1.0, p.max()))
        md.append(max(1.0, float(np.median(p))))
    return np.array(mx), np.array(md)


def fit_clearing(tr):
    X = CP._build_feature_matrix(tr)
    y = tr["units_bid"].clip(1, 100).astype(float).values
    out = {}
    for name, q in CP.QUANTILES.items():
        m = HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=200,
                                          max_depth=3, learning_rate=0.06,
                                          min_samples_leaf=20, l2_regularization=1.0,
                                          random_state=42)
        m.fit(X, y)
        out[name] = m
    return out


def pred_clearing(models, te):
    X = CP._build_feature_matrix(te)
    P = np.column_stack([np.clip(models[k].predict(X), 1, 100) for k in ("p25", "p50", "p90")])
    P.sort(axis=1)
    return P[:, 0], P[:, 1], P[:, 2]


def fit_lad(tr):
    X = _lin_X(tr)
    m = QuantileRegressor(quantile=0.5, alpha=0.0, solver="highs")
    m.fit(X, tr["units_bid"].values)
    return m


def _lin_X(df):
    X = CP._build_feature_matrix(df).copy()
    X["adp_missing"] = X["adp_score"].isna().astype(int)
    X["adp_score"] = X["adp_score"].fillna(0)
    X["week"] = X["week"].fillna(13)
    X["budget"] = (df["units_remaining"].fillna(50) / 100).clip(0, 1).values
    return X.drop(columns=["is_closer"]).values


def platt_old(te):
    """Pre-July faab_forecast point estimate (log-space sigmoid), with the
    unit-value term set to 0 (contemporaneous UV is not recoverable) and no
    call-up or closer labels (none exist in the data)."""
    out = []
    for _, r in te.iterrows():
        adp = r["nfbc_adp"]
        if pd.isna(adp) or adp <= 0:
            d = 0.0
        else:
            rs = 276
            if adp <= rs * .5:
                d = 1 - .15 * adp / (rs * .5)
            elif adp <= rs:
                d = .85 - .35 * (adp - rs * .5) / (rs * .5)
            elif adp <= 2 * rs:
                d = .5 - .35 * (adp - rs) / rs
            else:
                d = .15 * (1 - min(1, (adp - 2 * rs) / rs))
        mth = r["month"]
        timing = .9 if mth <= 4 else 1.0 if mth <= 6 else 1.15 if mth <= 7 else 1.25 if mth <= 8 else 1.1
        s = 0.55 * d * timing
        out.append(max(1.0, math.exp(2.39 / (1 + math.exp(-(3.05 * s - 1.08))))))
    return np.array(out)


def metrics(y, p, label, n_extra=None):
    y = np.asarray(y, float)
    p = np.asarray(p, float)
    big = y >= 10
    row = {"model": label, "n": len(y),
           "MAE": np.mean(np.abs(p - y)),
           "MAE_bids>=10": np.mean(np.abs(p[big] - y[big])) if big.any() else np.nan,
           "bias": np.mean(p - y),
           "spearman": spearmanr(p, y).correlation if len(set(p)) > 1 else np.nan}
    for X in (5, 10, 20):
        pos = y > X
        row[f"AUC>{X}"] = roc_auc_score(pos, p) if 0 < pos.sum() < len(y) and len(set(p)) > 1 else np.nan
    pos = y > 10
    row["recall>10"] = np.mean(p[pos] > 10) if pos.any() else np.nan
    row["precision>10"] = np.mean(y[p > 10] > 10) if (p > 10).any() else np.nan
    return row


def backtests(bids: pd.DataFrame):
    splits = []
    for Y in (2024, 2025, 2026):
        splits.append((f"{Y} (train {2021}-{Y-1})", bids[bids.year < Y], bids[bids.year == Y]))
    splits.append(("2026 after Jul 2 (train to Jul 1 2026)",
                   bids[bids.dt < MODEL_CUTOFF], bids[bids.dt >= MODEL_CUTOFF]))
    res, cov = [], []
    holdout_preds = None
    for label, tr, te in splits:
        y = te["units_bid"].values
        gbm = fit_gbm(tr)
        p_gbm = pred_gbm(gbm, te)
        p_gbm_max, p_gbm_med = gbm_market(gbm, te)
        cl = fit_clearing(tr)
        q25, q50, q90 = pred_clearing(cl, te)
        lad = fit_lad(tr)
        p_lad = np.clip(lad.predict(_lin_X(te)), 1, 100)
        med = float(tr["units_bid"].median())
        last = tr[tr.year == tr.year.max()]["units_bid"].median()
        tm = tr.groupby(["position_tier", "month"])["units_bid"].median()
        tmed = tr.groupby("position_tier")["units_bid"].median()
        p_tm = np.array([tm.get((a, b), tmed.get(a, med)) for a, b in zip(te.position_tier, te.month)])
        rows = [metrics(y, np.full(len(y), med), "Baseline: training median"),
                metrics(y, np.full(len(y), last), "Baseline: last-year median"),
                metrics(y, p_tm, "Baseline: median by position x month"),
                metrics(y, p_lad, "Baseline: linear median regression"),
                metrics(y, p_gbm, "GBM bid model (winner and its budget known)"),
                metrics(y, p_gbm_max, "GBM max over all teams (ex ante)"),
                metrics(y, q50, "Clearing-price p50")]
        if te.year.min() == 2026:
            rows.append(metrics(y, platt_old(te), "Old Platt sigmoid (pre-July tool)"))
        for r in rows:
            r["test_set"] = label
        res += rows
        for name, q, alpha in (("p25", q25, .25), ("p50", q50, .5), ("p90", q90, .9)):
            cov.append({"test_set": label, "quantile": name, "target": alpha,
                        "coverage": np.mean(y <= q), "pinball": mean_pinball_loss(y, q, alpha=alpha),
                        "n": len(y)})
        if label.startswith("2026 after"):
            holdout_preds = te.assign(p_gbm=p_gbm, p_gbm_max=p_gbm_max, q25=q25, q50=q50, q90=q90, p_lad=p_lad,
                                      p_platt=platt_old(te))
    df = pd.DataFrame(res)
    cols = ["test_set", "model", "n", "MAE", "MAE_bids>=10", "bias", "spearman",
            "AUC>5", "AUC>10", "AUC>20", "recall>10", "precision>10"]
    return df[cols], pd.DataFrame(cov), holdout_preds


def production_pickles(hold: pd.DataFrame):
    """Score the actual July 1 production pickles on the post-cutoff holdout."""
    try:
        bm = pickle.load(open(PROD_MODELS / "bid_model.pkl", "rb"))
        cp = pickle.load(open(PROD_MODELS / "clearing_price_model.pkl", "rb"))
    except Exception as e:
        return None, f"production pickles unavailable: {e}"
    y = hold["units_bid"].values
    pg, pgb, q = [], [], []
    for _, r in hold.iterrows():
        adp = r.nfbc_adp if pd.notna(r.nfbc_adp) else None
        pg.append(bm.predict(team=r.team, units_remaining=None, nfbc_adp=adp,
                             position_tier=r.position_tier, month=r.month, week=r.week))
        ub = r.units_remaining if pd.notna(r.units_remaining) and r.units_remaining > 0 else None
        pgb.append(bm.predict(team=r.team, units_remaining=ub, nfbc_adp=adp,
                              position_tier=r.position_tier, month=r.month, week=r.week))
        o = cp.predict(nfbc_adp=r.nfbc_adp if pd.notna(r.nfbc_adp) else None,
                       position_tier=r.position_tier, week=r.week, year=2026)
        q.append((o["p25"], o["p50"], o["p90"]))
    q = np.array(q)
    rows = [metrics(y, np.array(pg), "Production GBM pickle (budget unknown)"),
            metrics(y, np.array(pgb), "Production GBM pickle (replayed budget, winner known)"),
            metrics(y, q[:, 1], "Production clearing p50 pickle")]
    cov = {k: float(np.mean(y <= q[:, i])) for i, k in enumerate(("p25", "p50", "p90"))}
    return pd.DataFrame(rows), cov


def disagreement(h: pd.DataFrame):
    """When GBM and clearing p50 disagree by >= 3 units, who is closer?"""
    d = h.assign(gap=(h.p_gbm - h.q50).abs())
    dd = d[d.gap >= 3]
    gbm_closer = (np.abs(dd.p_gbm - dd.units_bid) < np.abs(dd.q50 - dd.units_bid)).sum()
    return {"n_disagree": int(len(dd)), "gbm_closer": int(gbm_closer),
            "clearing_closer": int(len(dd) - gbm_closer),
            "n_total": int(len(d))}


def awb_compare(bids26: pd.DataFrame, hold_models):
    """NFBC AWB price vs AYRL clearing on the matched subset (2026 rolling origin)."""
    m = bids26[bids26.awb_ayrl_eq.notna()].copy()
    tr = hold_models
    y = m.units_bid.values
    cl = fit_clearing(tr)
    _, q50, _ = pred_clearing(cl, m)
    rows = [metrics(y, m.awb_ayrl_eq.values, "NFBC AWB % of budget"),
            metrics(y, np.clip(0.7 * m.awb_ayrl_eq.values + 0.3 * q50, 1, 100),
                    "Tool blend 70% AWB + 30% p50"),
            metrics(y, q50, "Clearing p50 alone"),
            metrics(y, np.full(len(y), float(tr.units_bid.median())), "Training median")]
    return pd.DataFrame(rows)


# ===========================================================================
# Q3: realized value of 2026 adds
# ===========================================================================

def realized_2026(adds26: pd.DataFrame) -> pd.DataFrame:
    txns = load_txns(2026)
    ids = mlbam_ids(sorted(set(adds26.player_name)))
    send = SEASON_END[2026]
    rows = []
    for _, r in adds26.iterrows():
        pid = ids.get(r.norm, -1)
        group = "pitching" if r.is_pitcher else "hitting"
        start = r.eff
        end = tenure_end(r, txns, send)
        games = gamelog(pid, group) if pid > 0 else None
        if games is None:
            continue
        st = sum_window(games, start, end, group)
        pre = sum_window(games, date(2026, 3, 1), start, group)
        pre30 = sum_window(games, start - timedelta(days=30), start, group)
        s = sgp_of(st, group)
        drop_sgp = np.nan
        if r.dropped_name:
            dk = norm_name(r.dropped_name)
            did = ids.get(dk, -1)
            if did < 0:
                did = mlbam_ids([r.dropped_name]).get(dk, -1)
                ids[dk] = did
            if did > 0:
                dg = "pitching" if str(r.dropped_pos).upper() in ("P", "SP", "RP") else "hitting"
                drop_sgp = sgp_of(sum_window(gamelog(did, dg), start, end, dg), dg)["total"]
        weeks = max(0.0, (end - start).days / 7)
        if group == "pitching":
            role = "RP" if (st["games"] + pre["games"]) and (st["gs"] + pre["gs"]) / max(1, st["games"] + pre["games"]) < 0.5 else "SP"
        else:
            role = "Hitter"
        rows.append({**r.to_dict(), "end": end, "weeks": weeks, "group": group, "role": role,
                     "games": st["games"], "sgp": s["total"], "dropped_sgp_same_window": drop_sgp,
                     **{f"sgp_{k}": v for k, v in s.items() if k != "total"},
                     "pre_games": pre["games"],
                     "closer_ex_ante": int(group == "pitching" and pre30.get("sv", 0) >= 2),
                     "callup_ex_ante": int(pre["games"] <= 7 and r["dt"].date() >= date(2026, 4, 10))})
    df = pd.DataFrame(rows)
    df["sgp_per_week"] = df.sgp / df.weeks.replace(0, np.nan)
    # Replacement baseline: $0 adds' SGP per roster-week, by side and month
    zero = df[df.units_bid == 0]
    base = (zero.groupby(["group", "month"]).sgp.sum() / zero.groupby(["group", "month"]).weeks.sum())
    base_side = zero.groupby("group").sgp.sum() / zero.groupby("group").weeks.sum()
    df["repl_rate"] = [base.get((g, m), base_side[g]) for g, m in zip(df.group, df.month)]
    df["excess_sgp"] = df.sgp - df.repl_rate * df.weeks
    KEY["repl_rate_per_week"] = {k: round(float(v), 3) for k, v in base_side.items()}
    return df


def bucket(b):
    return "$0" if b == 0 else "$1" if b == 1 else "$2-4" if b <= 4 else "$5-9" if b <= 9 \
        else "$10-19" if b <= 19 else "$20+"


def churn_table(rv: pd.DataFrame):
    """Add-for-drop swaps: SGP of the added player minus SGP the dropped
    player produced elsewhere over the same window (what the swap gained)."""
    d = rv[rv.dropped_sgp_same_window.notna()].copy()
    d["net_swap_sgp"] = d.sgp - d.dropped_sgp_same_window
    d["paid"] = np.where(d.units_bid > 0, "bid>0", "$0")
    g = d.groupby(["team"]).agg(swaps=("net_swap_sgp", "size"), net_swap_sgp=("net_swap_sgp", "sum"),
                                share_positive=("net_swap_sgp", lambda x: (x > 0).mean())).reset_index()
    g["drop_fees_$"] = g.swaps * 25          # approx: $25 before Sep 1, $10 after
    g["$_per_net_SGP"] = np.where(g.net_swap_sgp > 0, g["drop_fees_$"] / g.net_swap_sgp, np.nan)
    tot = d.groupby("paid").agg(swaps=("net_swap_sgp", "size"), mean_net=("net_swap_sgp", "mean"),
                                median_net=("net_swap_sgp", "median"),
                                share_positive=("net_swap_sgp", lambda x: (x > 0).mean())).reset_index()
    KEY["swap_net_sgp_total"] = round(float(d.net_swap_sgp.sum()), 1)
    KEY["swap_n"] = int(len(d))
    return g.sort_values("net_swap_sgp", ascending=False), tot


def value_tables(rv: pd.DataFrame):
    rv = rv.assign(bucket=rv.units_bid.map(bucket))
    order = ["$0", "$1", "$2-4", "$5-9", "$10-19", "$20+"]

    def agg(g):
        u = g.units_bid.sum()
        return pd.Series({
            "n": len(g), "units": u, "mean_bid": g.units_bid.mean(),
            "weeks_on_roster": g.weeks.mean(),
            "SGP_per_add": g.sgp.mean(), "excess_SGP_per_add": g.excess_sgp.mean(),
            "SGP_per_week": g.sgp.sum() / max(1e-9, g.weeks.sum()),
            "excess_SGP_per_unit": g.excess_sgp.sum() / u if u > 0 else np.nan,
            "units_per_excess_SGP": u / g.excess_sgp.sum() if u > 0 and g.excess_sgp.sum() > 0 else np.nan,
            "share_negative": (g.excess_sgp < 0).mean()})
    t_b = rv.groupby("bucket").apply(agg).reindex(order).reset_index()
    t_role = rv.groupby("role").apply(agg).reset_index()
    rv["month_name"] = rv.month.map({3: "Mar-Apr", 4: "Mar-Apr", 5: "May", 6: "Jun", 7: "Jul",
                                     8: "Aug", 9: "Sep"})
    t_m = rv.groupby("month_name").apply(agg).reindex(["Mar-Apr", "May", "Jun", "Jul", "Aug", "Sep"]).reset_index()
    seg = []
    for name, mask in (("Ex-ante closer (2+ SV prior 30 days)", rv.closer_ex_ante == 1),
                       ("Call-up (7 or fewer MLB games before add)", rv.callup_ex_ante == 1),
                       ("Other", (rv.closer_ex_ante == 0) & (rv.callup_ex_ante == 0))):
        g = rv[mask]
        for paid, gm in (("bid>0", g[g.units_bid > 0]), ("$0", g[g.units_bid == 0])):
            if len(gm):
                seg.append({"segment": name, "paid": paid, **agg(gm).to_dict()})
    t_seg = pd.DataFrame(seg)
    top = rv[rv.units_bid >= 10].sort_values("units_bid", ascending=False)[
        ["player_name", "team", "eff", "units_bid", "weeks", "games", "sgp", "excess_sgp"]]
    # Regression: excess SGP on bid (paid adds) with month controls
    paid = rv[rv.units_bid > 0]
    X = np.column_stack([np.ones(len(paid)), paid.units_bid, paid.weeks])
    beta = np.linalg.lstsq(X, paid.excess_sgp.values, rcond=None)[0]
    KEY["reg_excess_sgp_on_bid"] = {"const": round(beta[0], 3), "per_unit": round(beta[1], 4),
                                    "per_week": round(beta[2], 4), "n": int(len(paid))}
    KEY["spearman_bid_excess"] = round(float(spearmanr(paid.units_bid, paid.excess_sgp).correlation), 3)
    return t_b, t_role, t_m, t_seg, top


# ===========================================================================
# Q4: the tool's exchange rate
# ===========================================================================

def tool_exchange_rate():
    """Units per SGP implied by sgp_engine.compute_all_unit_values on the
    final-season blended full-season projections."""
    try:
        from projections import get_blended_batting, get_blended_pitching
        from sgp_engine import compute_all_unit_values, load_or_compute_denominators
        bat, pit = get_blended_batting(), get_blended_pitching()
        uv = compute_all_unit_values(bat, pit, load_or_compute_denominators(), year=2026)
    except Exception as e:
        return None, str(e)
    out = []
    for side in ("batting", "pitching"):
        u = uv[(uv.side == side) & (uv.unit_value > 1)]
        slope = np.polyfit(u.total_sgp, u.unit_value, 1)[0]
        out.append({"side": side, "players_valued": len(u),
                    "units_per_SGP_above_replacement": slope,
                    "SGP_per_unit": 1 / slope,
                    "replacement_SGP": float((u.total_sgp - u.unit_value / slope).median())})
    return pd.DataFrame(out), None


# ===========================================================================
# Q5: team spend pacing
# ===========================================================================

def team_pacing(adds26, rv, standings):
    rows = []
    for team, g in adds26.groupby("team"):
        b = g[g.units_bid > 0]
        by = lambda m0, m1: int(b[(b.dt.dt.month >= m0) & (b.dt.dt.month <= m1)].units_bid.sum())
        r = rv[rv.team == team]
        rows.append({"team": team, "final_rank": standings[team]["rank"],
                     "final_pts": standings[team]["points"],
                     "units_spent": int(b.units_bid.sum()),
                     "Mar-Apr": by(3, 4), "May-Jun": by(5, 6), "Jul": by(7, 7), "Aug-Sep": by(8, 9),
                     "spent_by_Aug5": int(b[b.dt < datetime(2026, 8, 5)].units_bid.sum()),
                     "n_paid_adds": len(b), "n_free_adds": int((g.units_bid == 0).sum()),
                     "max_bid": int(b.units_bid.max()) if len(b) else 0,
                     "FAAB_excess_SGP": r.excess_sgp.sum(),
                     "FAAB_total_SGP": r.sgp.sum(),
                     "excess_SGP_per_unit": r.excess_sgp.sum() / max(1, r.units_bid.sum())})
    t = pd.DataFrame(rows).sort_values("final_rank")
    KEY["spend_vs_rank_spearman"] = round(float(spearmanr(t.units_spent, t.final_pts).correlation), 3)
    KEY["early_share_vs_pts_spearman"] = round(float(spearmanr(
        t["Mar-Apr"] / t.units_spent.clip(lower=1), t.final_pts).correlation), 3)
    KEY["faab_excess_vs_pts_spearman"] = round(float(spearmanr(t.FAAB_excess_SGP, t.final_pts).correlation), 3)
    return t


def shadow_price(rv):
    """Marginal excess SGP per unit by month for paid adds, and by remaining weeks."""
    paid = rv[rv.units_bid > 0].copy()
    paid["weeks_left"] = [(SEASON_END[2026] - e).days / 7 for e in paid.eff]
    paid["window"] = pd.cut(paid.weeks_left, [0, 6, 12, 18, 30],
                            labels=["<=6 wks left", "6-12", "12-18", "18+"])
    g = paid.groupby("window", observed=True)
    t = pd.DataFrame({"n_paid": g.size(), "units": g.units_bid.sum(),
                      "excess_SGP": g.excess_sgp.sum()}).reset_index()
    t["excess_SGP_per_unit"] = t.excess_SGP / t.units
    # Free adds in the same windows (what $0 buys)
    free = rv[rv.units_bid == 0].copy()
    free["weeks_left"] = [(SEASON_END[2026] - e).days / 7 for e in free.eff]
    free["window"] = pd.cut(free.weeks_left, [0, 6, 12, 18, 30],
                            labels=["<=6 wks left", "6-12", "12-18", "18+"])
    t["n_free_adds"] = free.groupby("window", observed=True).size().reindex(t.window).values
    return t


# ===========================================================================
# Q6: fees and move volume
# ===========================================================================

def fees_tables():
    rows = []
    for y in range(2021, 2027):
        st = json.load(open(DATA_DIR / "league_history" / f"standings_{y}.json"))
        pts = {s["team"]: float(s["total_pts"]) for s in st["standings"]}
        txns = load_txns(y)
        for team in pts:
            tt = [t for t in txns if t["team"] == team]
            acts = [p["action_type"] for t in tt for p in t["players"]]
            rows.append({"year": y, "team": team, "pts": pts[team],
                         "fees_$": sum(float(t.get("cost") or 0) for t in tt),
                         "adds": acts.count("Add"), "drops": acts.count("Drop"),
                         "il_moves": acts.count("IL"), "trades_in": acts.count("Trade"),
                         "units_bid": sum(int(p.get("units_bid") or 0) for t in tt for p in t["players"]
                                          if p["action_type"] == "Add")})
    f = pd.DataFrame(rows)
    f["pts_z"] = f.groupby("year").pts.transform(lambda s: (s - s.mean()) / s.std())
    f["fees_z"] = f.groupby("year")["fees_$"].transform(lambda s: (s - s.mean()) / s.std())
    by_year = []
    for y, g in f.groupby("year"):
        by_year.append({"year": y, "teams": len(g), "mean_fees_$": g["fees_$"].mean(),
                        "max_fees_$": g["fees_$"].max(),
                        "spearman(fees, pts)": spearmanr(g["fees_$"], g.pts).correlation,
                        "spearman(adds, pts)": spearmanr(g.adds, g.pts).correlation})
    by_year.append({"year": "pooled (z within year)", "teams": len(f), "mean_fees_$": f["fees_$"].mean(),
                    "max_fees_$": f["fees_$"].max(),
                    "spearman(fees, pts)": spearmanr(f.fees_z, f.pts_z).correlation,
                    "spearman(adds, pts)": spearmanr(f.groupby("year").adds.transform(lambda s: (s - s.mean()) / s.std()), f.pts_z).correlation})
    t26 = f[f.year == 2026].sort_values("pts", ascending=False)[
        ["team", "pts", "fees_$", "adds", "drops", "il_moves", "trades_in", "units_bid"]]
    return pd.DataFrame(by_year), t26, f


def fee_mix_2026():
    rows = []
    for t in load_txns(2026):
        acts = {p["action_type"] for p in t["players"]}
        c = float(t.get("cost") or 0)
        kind = ("Trade" if "Trade" in acts else "Drop (+add)" if "Drop" in acts else
                "IL / ILPU" if ("IL" in acts or "Add" in acts) else "Other")
        rows.append({"team": t["team"], "kind": kind, "cost": c})
    d = pd.DataFrame(rows)
    piv = d.pivot_table(index="team", columns="kind", values="cost", aggfunc="sum", fill_value=0)
    piv["total_$"] = piv.sum(axis=1)
    piv["share_of_league_fees"] = piv["total_$"] / piv["total_$"].sum()
    return piv.sort_values("total_$", ascending=False).reset_index()


def within_season_2026():
    """Moves after Jun 3 vs points gained Jun 3 -> final and vs final minus
    the Jun 3 projection (luck-adjusted residual)."""
    snap = json.load(open(DATA_DIR / "forecast_snapshots" / "forecast_2026_2026-06-03.json"))
    act = {k: v["points"] for k, v in snap["actual_standings"].items()}
    proj = {r["team"]: r["proj_points"] for r in snap["projected_standings"]}
    st = json.load(open(DATA_DIR / "league_history" / "standings_2026.json"))
    fin = {s["team"]: float(s["total_pts"]) for s in st["standings"]}
    txns = [t for t in load_txns(2026) if parse_dt(t["date_dt"]) >= datetime(2026, 6, 3)]
    rows = []
    for team in fin:
        tt = [t for t in txns if t["team"] == team]
        rows.append({"team": team, "pts_Jun3": act.get(team), "proj_Jun3": proj.get(team),
                     "final": fin[team], "gain_vs_Jun3_actual": fin[team] - act.get(team, np.nan),
                     "final_minus_Jun3_proj": fin[team] - proj.get(team, np.nan),
                     "fees_after_Jun3": sum(float(t.get("cost") or 0) for t in tt),
                     "adds_after_Jun3": sum(p["action_type"] == "Add" for t in tt for p in t["players"]),
                     "units_after_Jun3": sum(int(p.get("units_bid") or 0) for t in tt for p in t["players"]
                                             if p["action_type"] == "Add")})
    t = pd.DataFrame(rows).sort_values("final", ascending=False)
    KEY["within_2026_spearman_adds_vs_resid"] = round(float(spearmanr(t.adds_after_Jun3, t.final_minus_Jun3_proj).correlation), 3)
    KEY["within_2026_spearman_fees_vs_resid"] = round(float(spearmanr(t.fees_after_Jun3, t.final_minus_Jun3_proj).correlation), 3)
    return t


# ===========================================================================
# Q7: defect checks
# ===========================================================================

def defect_checks(adds_all, adds26):
    out = []
    # (a) Budget replay vs Ken's end-of-season balances
    spent = adds26.groupby("team").units_bid.sum()
    over = spent[spent > 100]
    out.append({"check": "Budget replay ignores traded units",
                "result": f"{len(over)} of {spent.size} teams replay to >100 units spent "
                          f"({', '.join(f'{k} {v}' for k, v in over.items())}); replay clamps them to 0 left"})
    zero_rows = adds26[(adds26.units_bid > 0) & (adds26.units_remaining == 0)]
    out.append({"check": "Training rows with replayed budget = 0 at bid time (2026)",
                "result": f"{len(zero_rows)} of {(adds26.units_bid > 0).sum()} paid 2026 adds"})
    # (b) Pitcher position labels
    p26 = adds26[adds26.is_pitcher == 1]
    out.append({"check": "RP / closer features in 2026 data",
                "result": f"{(p26.position_tier == 'RP').sum()} of {len(p26)} pitcher adds tagged RP; "
                          f"is_closer = 1 on {int(adds_all.is_closer.sum())} of {len(adds_all)} rows (all years)"})
    hist = adds_all[(adds_all.year < 2026) & (adds_all.is_pitcher == 1)]
    out.append({"check": "Pitcher labels 2021-2025",
                "result": f"RP {int((hist.position == 'RP').sum())}, SP {int((hist.position == 'SP').sum())}, "
                          f"generic P {int((hist.position == 'P').sum())} (P maps to SP tier)"})
    # (c) ADP availability
    out.append({"check": "NFBC ADP coverage of paid adds",
                "result": f"2021-2025: 0 of {int(((adds_all.year < 2026) & (adds_all.units_bid > 0)).sum())}; "
                          f"2026: {int(adds26[adds26.units_bid > 0].nfbc_adp.notna().sum())} of "
                          f"{int((adds26.units_bid > 0).sum())}. ADP files are untracked in git, so a fresh "
                          f"checkout retrains with no ADP at all"})
    # (d) NFBC market cache staleness and fuzzy matching
    try:
        latest = json.load(open(DATA_DIR / "faab_market" / "faab_market_latest.json"))
        wk = pd.Series([v.get("week") for v in latest.values()]).dropna()
        out.append({"check": "faab_market_latest.json staleness",
                    "result": f"{len(latest)} entries, NFBC weeks {int(wk.min())}-{int(wk.max())}; "
                              f"{int((wk <= wk.max() - 4).sum())} entries are 4+ weeks older than the newest, "
                              "and load_market_data() applies no age filter"})
        import faab_scraper
        wrong, hits = [], 0
        for n in sorted(set(adds26.player_name)):
            md = faab_scraper.load_market_data(n)
            if md is None:
                continue
            hits += 1
            if not norm_name(md.player_name).startswith(norm_name(n)):
                wrong.append(f"{n} -> {md.player_name}")
        out.append({"check": "load_market_data() substring fallback",
                    "result": f"{hits} of {adds26.player_name.nunique()} 2026 added names get a market record "
                              f"(any week); {len(wrong)} resolve to a different player. Some stored names "
                              "carry a position/team suffix, so exact lookup fails and the substring path is "
                              "what matches"})
    except Exception as e:
        out.append({"check": "NFBC market cache", "result": f"error: {e}"})
    # (e) Production GBM importances
    try:
        bm = pickle.load(open(PROD_MODELS / "bid_model.pkl", "rb"))
        fi = bm.feature_importances()
        team_imp = fi[fi.feature.str.startswith("team_")].importance.sum()
        out.append({"check": "Production GBM feature importance",
                    "result": f"budget_fraction {fi.set_index('feature').importance['budget_fraction']:.2f}, "
                              f"team one-hots combined {team_imp:.2f}, adp_score "
                              f"{fi.set_index('feature').importance['adp_score']:.2f}"})
    except Exception as e:
        out.append({"check": "Production GBM feature importance", "result": f"unavailable: {e}"})
    try:
        log = pd.read_json(DATA_DIR / "league_history" / "faab_sgp_log.jsonl", lines=True)
        u = log.drop_duplicates(["date", "player", "bid"])
        ev = u.unit_value - u.bid
        out.append({"check": "Tool EV on logged FAAB evaluations (faab_sgp_log.jsonl)",
                    "result": f"{len(u)} unique evaluations, projection_mode full_season on "
                              f"{int((u.projection_mode == 'full_season').sum())}; unit_value median "
                              f"{u.unit_value.median():.1f} vs bid median {u.bid.median():.0f}; "
                              f"EV = UV - bid negative on {int((ev < 0).sum())}, below -3 on {int((ev < -3).sum())}"})
    except Exception as e:
        out.append({"check": "faab_sgp_log", "result": f"error: {e}"})
    return pd.DataFrame(out)


def bootstrap(rv, n=2000, seed=7):
    """Bootstrap 90% intervals for excess SGP per unit in key groups."""
    rng = np.random.default_rng(seed)
    paid = rv[rv.units_bid > 0].copy()
    paid["weeks_left"] = [(SEASON_END[2026] - e).days / 7 for e in paid.eff]
    groups = {"all paid adds": paid,
              "bid $1": paid[paid.units_bid == 1],
              "bid $2-9": paid[(paid.units_bid >= 2) & (paid.units_bid <= 9)],
              "bid $10+": paid[paid.units_bid >= 10],
              "18+ weeks left": paid[paid.weeks_left >= 18],
              "under 18 weeks left": paid[paid.weeks_left < 18]}
    rows = []
    for k, g in groups.items():
        e, u = g.excess_sgp.values, g.units_bid.values
        bs = []
        for _ in range(n):
            i = rng.integers(0, len(g), len(g))
            bs.append(e[i].sum() / u[i].sum())
        rows.append({"group": k, "n": len(g), "units": int(u.sum()),
                     "excess_SGP_per_unit": e.sum() / u.sum(),
                     "p05": np.percentile(bs, 5), "p95": np.percentile(bs, 95),
                     "excess_SGP_per_100_units": 100 * e.sum() / u.sum()})
    return pd.DataFrame(rows)


# ===========================================================================

def main():
    adds = attach_awb(attach_adp(build_adds(range(2021, 2027))))
    bids = adds[(adds.units_bid >= 1) & (adds.units_bid <= 100)].reset_index(drop=True)
    adds26 = adds[adds.year == 2026].reset_index(drop=True)
    KEY["n_paid_adds_by_year"] = bids.groupby("year").size().to_dict()
    KEY["n_holdout_post_cutoff"] = int((bids.dt >= MODEL_CUTOFF).sum())
    KEY["losing_bids_recorded"] = False

    print("Q1/Q2 backtests ...")
    bt, cov, hold = backtests(bids)
    write_table(bt, "q1_backtest")
    write_table(cov, "q2_quantile_coverage", ".3f")
    prod, prod_cov = production_pickles(hold)
    if prod is not None:
        write_table(prod, "q1_production_pickles_holdout")
        KEY["production_clearing_coverage_holdout"] = prod_cov
    KEY["disagreement_holdout"] = disagreement(hold)
    awb = awb_compare(bids[bids.year == 2026], bids[bids.year < 2026])
    write_table(awb, "q1_nfbc_awb_subset")
    hold[["dt", "team", "player_name", "units_bid", "p_gbm", "q25", "q50", "q90", "p_platt"]] \
        .to_csv(TABLE_DIR / "q1_holdout_predictions.csv", index=False)
    big = hold[hold.units_bid >= 15][["player_name", "team", "units_bid", "p_gbm", "q50", "q90"]]
    write_table(big.sort_values("units_bid", ascending=False), "q2_holdout_big_bids", ".1f")

    print("Q3 realized value ...")
    rv = realized_2026(adds26)
    rv.drop(columns=["dt"]).assign(dt=rv.dt.astype(str)).to_csv(TABLE_DIR / "q3_realized_adds_2026.csv", index=False)
    KEY["n_realized_rows"] = int(len(rv))
    t_b, t_role, t_m, t_seg, top = value_tables(rv)
    write_table(t_b, "q3_value_by_bid")
    write_table(t_role, "q3_value_by_role")
    write_table(t_m, "q3_value_by_month")
    write_table(t_seg, "q3_value_by_segment")
    write_table(top, "q3_big_bids", ".1f")
    write_table(bootstrap(rv), "q3_bootstrap_value_per_unit", ".3f")
    ch_team, ch_tot = churn_table(rv)
    write_table(ch_team, "q6_swap_value_by_team", ".2f")
    write_table(ch_tot, "q6_swap_value_overall", ".2f")

    print("Q4 exchange rate ...")
    ex, err = tool_exchange_rate()
    if ex is not None:
        write_table(ex, "q4_tool_exchange_rate", ".3f")
    else:
        KEY["tool_exchange_rate_error"] = err
    sp = shadow_price(rv)
    write_table(sp, "q4_shadow_price_by_weeks_left", ".3f")
    paid = rv[rv.units_bid > 0]
    KEY["market_units_per_excess_sgp_all_paid"] = round(float(paid.units_bid.sum() / paid.excess_sgp.sum()), 2) \
        if paid.excess_sgp.sum() > 0 else None

    print("Q5 team pacing ...")
    st = json.load(open(DATA_DIR / "league_history" / "standings_2026.json"))["by_team"]
    tp = team_pacing(adds26, rv, st)
    write_table(tp, "q5_team_pacing", ".1f")
    tw = adds26[(adds26.team == "Trade Winds") & (adds26.units_bid > 0)]
    tw_rv = rv[(rv.team == "Trade Winds") & (rv.units_bid > 0)][
        ["player_name", "eff", "units_bid", "weeks", "sgp", "excess_sgp"]].sort_values("eff")
    write_table(tw_rv, "q5_trade_winds_paid_adds", ".1f")

    print("Q6 fees ...")
    fy, f26, fall = fees_tables()
    write_table(fy, "q6_fees_by_year")
    write_table(f26, "q6_fees_2026", ".1f")
    write_table(fee_mix_2026(), "q6_fee_mix_2026", ".2f")
    ws = within_season_2026()
    write_table(ws, "q6_within_season_2026", ".1f")

    print("Q7 defect checks ...")
    write_table(defect_checks(adds, adds26), "q7_defect_checks")

    json.dump(KEY, open(TABLE_DIR / "key_numbers.json", "w"), indent=2, default=str)
    print(json.dumps(KEY, indent=2, default=str))


if __name__ == "__main__":
    main()
