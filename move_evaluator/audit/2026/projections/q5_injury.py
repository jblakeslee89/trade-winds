"""
Q5: does the injury model predict 2026 IL time?

Outcome (same definitions as il_panel.py): any IL placement between the
2026-03-15 reference date and 2026-09-28 ("event"), and total IL days
(placement-to-activation pairs; open stints capped at season end), from the
committed MLB transaction cache data/il_history/il_2026.csv.

Features as of 2026-03-15: prior1 = stints starting in the prior 365 days,
prior2 = stints 365-730 days back, prior1 IL days, position group, age.

Models scored:
  real_outcome   il_event_model.json (logistic, trained on 2023-2025 only,
                 so 2026 is a true out-of-sample test)
  legacy_gbm_real_inputs  the original synthetic-label GradientBoosting model
                 (snapshot code at 2ea832b) fed the real features above
  legacy_as_displayed     the draft-board label: same GBM called with
                 il_stints=0 and no age (relevant set only; that is what
                 draft_values passed on draft day)
  baseline_age_days   logistic on age + prior-year IL days, fit on 2023-2025
  baseline_any_prior  1 if any IL stint in the prior 365 days

Populations: (1) the il_panel population (players in MLB in both 2025 and
2026), (2) the draft-day relevant set (300 hitters + 250 pitchers, including
players who never reached MLB in 2026).
"""
from __future__ import annotations

import json
import sys
import warnings
from datetime import date

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score

import base
import common as c

warnings.filterwarnings("ignore")
sys.path.insert(0, str(c.ME_DIR))
import il_panel  # noqa: E402  (read-only use of cached IL files)

REF = pd.Timestamp("2026-03-15")
END = pd.Timestamp("2026-09-28")


def stints() -> pd.DataFrame:
    s = il_panel.load_all_stints()          # all years cached on disk; no network
    return s.sort_values("start")


def features_for(pids, s: pd.DataFrame, ref: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    lo1, lo2 = ref - pd.Timedelta(days=365), ref - pd.Timedelta(days=730)
    idx = {pid: g for pid, g in s.groupby("player_id")}
    rows = []
    for pid in pids:
        g = idx.get(int(pid))
        if g is None:
            rows.append(dict(player_id=int(pid), prior1=0, prior2=0, prior1_days=0,
                             last_days_ago=999, event=0, il_days=0, n_stints=0))
            continue
        w1 = g[(g["start"] >= lo1) & (g["start"] < ref)]
        w2 = g[(g["start"] >= lo2) & (g["start"] < lo1)]
        sw = g[(g["start"] >= ref) & (g["start"] <= end)]
        past = g[g["start"] < ref]
        last = (ref - past["start"].max()).days if len(past) else 999
        rows.append(dict(player_id=int(pid), prior1=len(w1), prior2=len(w2),
                         prior1_days=int(w1["days"].sum()), last_days_ago=min(last, 999),
                         event=int(len(sw) > 0), il_days=int(sw["days"].clip(upper=186).sum()),
                         n_stints=len(sw)))
    return pd.DataFrame(rows)


def legacy_gbm():
    """Synthetic-label GBM exactly as the draft-day snapshot trains it."""
    snap = c.snapshot_dir(c.DRAFT_SHA)
    import importlib.util
    spec = importlib.util.spec_from_file_location("injury_model_2ea832b", snap / "injury_model.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.MODEL_PATH = c.CACHE / "injury_risk_model_2ea832b.pkl"
    return mod, mod.InjuryRiskModel.load()


def legacy_label(score):
    return np.select([score < 2.5, score < 4.5, score < 6.5, score < 9.0],
                     ["Low", "Moderate", "Elevated", "High"], "Severe")


def p_label(p):
    return np.select([p < 0.35, p < 0.45, p < 0.55, p < 0.70],
                     ["Low", "Moderate", "Elevated", "High"], "Severe")


def score_all(df: pd.DataFrame, art: dict, base_clf, mod, model) -> pd.DataFrame:
    df = df.copy()
    X = il_panel._design(df)
    z = art["intercept"] + X @ np.array(art["coef"])
    df["p_real"] = np.clip(1 / (1 + np.exp(-z)), 0.02, 0.90)
    df["tier_real"] = p_label(df["p_real"])
    Xb = np.column_stack([np.nan_to_num(df["age"].to_numpy(float), nan=28.0),
                          df["prior1_days"].to_numpy(float)])
    df["p_base"] = base_clf.predict_proba(Xb)[:, 1]
    df["any_prior"] = (df["prior1"] > 0).astype(float)
    pos_map = {"P": "SP", "C": "C", "B": "OF"}
    sc = []
    for _, r in df.iterrows():
        is_p = r["pos_group"] == "P"
        f = mod.build_features(int(r["prior1"] + r["prior2"]), int(r["last_days_ago"]),
                               pos_map[r["pos_group"]], None if is_p else 550,
                               160.0 if is_p else None,
                               None if not np.isfinite(r["age"]) else int(r["age"]), is_p)
        sc.append(float(np.clip(model._est.predict(f.reshape(1, -1))[0], 0, 10)))
    df["gbm_real_inputs"] = sc
    df["tier_gbm"] = legacy_label(df["gbm_real_inputs"])
    return df


def metrics(df: pd.DataFrame, pop: str) -> list:
    rows = []
    preds = {"real_outcome (artifact)": df["p_real"],
             "legacy_gbm_real_inputs": df["gbm_real_inputs"],
             "baseline_age_+_prior_IL_days": df["p_base"],
             "baseline_any_prior_IL": df["any_prior"]}
    if "gbm_displayed" in df.columns:
        preds["legacy_as_displayed (draft board)"] = df["gbm_displayed"]
    for k, v in preds.items():
        m = v.notna()
        y = df.loc[m, "event"]
        r = {"population": pop, "model": k, "n": int(m.sum()), "event_rate": y.mean(),
             "auc_event": roc_auc_score(y, v[m]) if v[m].nunique() > 1 else 0.5,
             "spearman_il_days": c.spearman(v[m], df.loc[m, "il_days"])}
        if k.startswith("real") or k.startswith("baseline_age"):
            r["brier"] = brier_score_loss(y, v[m])
            r["brier_climatology"] = brier_score_loss(y, np.full(len(y), y.mean()))
            r["mean_pred"] = v[m].mean()
        rows.append(r)
    return rows


def tier_rows(df, tcol, pop, label):
    rows = []
    for t in ["Low", "Moderate", "Elevated", "High", "Severe"]:
        g = df[df[tcol] == t]
        if len(g) == 0:
            continue
        rows.append({"population": pop, "model": label, "tier": t, "n": len(g),
                     "pred_p_mean": g["p_real"].mean() if label == "real_outcome" else np.nan,
                     "il_event_rate": g["event"].mean(), "mean_il_days": g["il_days"].mean()})
    return rows


def run():
    s = stints()
    art = json.loads((c.ME_DIR / "data/il_history/il_event_model.json").read_text())
    mod, model = legacy_gbm()

    # training panel for the trivial baseline (2023-2025, il_panel definitions)
    train = il_panel.build_panel()
    clf = LogisticRegression(max_iter=2000).fit(
        np.column_stack([np.nan_to_num(train["age"].to_numpy(float), nan=28.0),
                         train["prior1_days"].to_numpy(float)]), train["event"])

    # population 1: established 2026 players
    pl26 = pd.read_csv(c.ME_DIR / "data/il_history/players_2026.csv")
    pl25 = pd.read_csv(c.ME_DIR / "data/il_history/players_2025.csv")
    pop = pl26[pl26["player_id"].isin(set(pl25["player_id"]))].copy()
    f = features_for(pop["player_id"], s, REF, END)
    pop = pop.merge(f, on="player_id")
    pop["pos_group"] = pop["position"].map(il_panel._pos_group)
    pop["age"] = pop["birth_date"].map(lambda b: il_panel._age_at(b, REF.date()))
    pop = score_all(pop, art, clf, mod, model)

    # population 2: draft-day relevant set
    births = pd.concat([pl26, pl25]).drop_duplicates("player_id").set_index("player_id")["birth_date"]
    rel = []
    for side in ("batting", "pitching"):
        p = base.build(side)
        p = p[p["relevant"] & (p["mlbam"] != "")].copy()
        p["player_id"] = p["mlbam"].astype(int)
        p["pos_group"] = "P" if side == "pitching" else np.where(p["position"] == "C", "C", "B")
        p["side"] = side
        rel.append(p[["player_id", "name", "side", "pos_group", "injury_risk_score",
                      "injury_risk_label", "tool_pa" if side == "batting" else "tool_ip"]]
                   .rename(columns={"tool_pa": "proj_vol", "tool_ip": "proj_vol"}))
    rel = pd.concat(rel, ignore_index=True)
    rel["age"] = rel["player_id"].map(births).map(
        lambda b: il_panel._age_at(b, REF.date()) if isinstance(b, str) else np.nan)
    rel = rel.merge(features_for(rel["player_id"], s, REF, END), on="player_id")
    rel = score_all(rel, art, clf, mod, model)
    rel["gbm_displayed"] = rel["injury_risk_score"]

    mrows = metrics(pop, "established MLB players") + metrics(rel, "draft-day relevant set")
    mt = pd.DataFrame(mrows)
    trows = (tier_rows(pop, "tier_real", "established MLB players", "real_outcome")
             + tier_rows(rel, "tier_real", "draft-day relevant set", "real_outcome")
             + tier_rows(rel, "injury_risk_label", "draft-day relevant set", "legacy_as_displayed")
             + tier_rows(pop, "tier_gbm", "established MLB players", "legacy_gbm_real_inputs"))
    tt = pd.DataFrame(trows)
    # calibration deciles of the real-outcome model (established pop)
    pop["dec"] = pd.qcut(pop["p_real"].rank(method="first"), 5, labels=False)
    cal = pop.groupby("dec").agg(n=("event", "size"), pred=("p_real", "mean"),
                                 obs=("event", "mean"), il_days=("il_days", "mean")).reset_index()
    cal = cal.rename(columns={"dec": "quintile"})
    # synthetic-label confirmation: training targets are a formula, not outcomes
    syn = pd.DataFrame([{
        "check": "legacy GBM target",
        "finding": "y = hand-written score formula (base by stint count + modifiers + N(0,0.4) noise) "
                   "on 3000 randomly generated profiles; no real IL outcome used "
                   "(injury_model._generate_training_data, unchanged since 2ea832b)"},
        {"check": "draft-day inputs",
         "finding": "draft_values._add_injury_info called model.score(il_stints=0, no age): "
                    "label varied only with position and projected workload"},
        {"check": "draft-day label spread (relevant set)",
         "finding": rel["injury_risk_label"].value_counts().to_dict().__repr__()},
        {"check": "current real-outcome model",
         "finding": f"logistic on prior1/prior2/pos/age, trained {art['train_years']} "
                    f"(CV AUC {art['cv']['auc_pooled']}); InjuryRiskModel.score prefers it since July 2026"}])
    c.save(mt, "q5_metrics")
    c.save(tt, "q5_tiers")
    c.save(cal, "q5_calibration_real_model")
    c.save(syn, "q5_synthetic_check")
    print(mt.to_string()); print(tt.to_string()); print(cal.to_string()); print(syn.to_string())
    return mt, tt, cal, syn


if __name__ == "__main__":
    run()
