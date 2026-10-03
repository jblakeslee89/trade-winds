"""
Q4: does the PA/IP confidence tier predict realized playing-time shortfall?

Two versions of the tier, both on draft-day projections:
  - draftday: the tier the draft board actually showed (snapshot code at
    2ea832b via compute_draft_values: injury input il_stints=0, no age)
  - current:  the CURRENT evaluator path (evaluator.py) applied to the same
    draft-day lines: injury score from the real-outcome IL model with actual
    IL history as of 2026-03-15 and the residual il_probability discount

Outcome: realized PA (IP) as a share of the tool's projected PA (IP), and a
"shortfall" flag = realized below 75% of projected.
Baseline: the projected volume alone (bigger projection = safer).
"""
from __future__ import annotations

import subprocess
from datetime import date

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

import base
import common as c

TIER_ORDER = ["High", "Moderate", "Low", "Speculative"]


def current_tiers(side: str) -> pd.DataFrame:
    fp = c.CACHE / f"curtier_{side}.csv"
    if fp.exists():
        return pd.read_csv(fp)
    p = base.build(side)
    p = p[p["total_sgp"].notna()]
    vol = "pa" if side == "batting" else "ip"
    inp = p[["key", "name", "position", f"tool_{vol}"] +
            (["tool_gs", "tool_g"] if side == "pitching" else [])].copy()
    tmp = c.CACHE / f"curtier_in_{side}.csv"
    inp.to_csv(tmp, index=False)
    code = f"""
import sys, warnings; warnings.filterwarnings('ignore')
sys.path.insert(0, {str(c.ME_DIR)!r})
import socket
socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(OSError('no net'))
from datetime import date
import pandas as pd
import il_panel
il_panel.player_feature_index(ref=date(2026, 3, 15))
import injury_model
from pathlib import Path
injury_model.MODEL_PATH = Path({str(c.CACHE / 'injury_risk_model_current.pkl')!r})
from injury_model import InjuryRiskModel, score_from_il_summary, il_probability
from pa_confidence import assess_playing_time
m = InjuryRiskModel.load()
df = pd.read_csv({str(tmp)!r})
side = {side!r}
out = []
for _, r in df.iterrows():
    pos = str(r['position']) if pd.notna(r['position']) else ''
    v = float(r['tool_{vol}'])
    rs, rl, st = score_from_il_summary(m, r['name'], None, position=pos,
        projected_pa=int(v) if side == 'batting' else None,
        projected_ip=v if side == 'pitching' else None, age=None)
    ilp = il_probability(r['name'], side=side, window_fraction=1.0, position=pos)
    kw = dict(side=side, injury_risk_score=rs, position=pos, il_prob=ilp)
    if side == 'batting':
        kw['projected_pa'] = int(v)
    else:
        kw['projected_ip'] = v
        kw['gs'] = int(r['tool_gs']) if pd.notna(r['tool_gs']) else None
        kw['g'] = int(r['tool_g']) if pd.notna(r['tool_g']) else None
    pc = assess_playing_time(**kw)
    out.append(dict(key=r['key'], cur_risk=rs, cur_label=rl, cur_stints=st,
                    cur_p_season=ilp['p_event_season'], cur_score=pc.confidence_score,
                    cur_tier=pc.confidence_tier, cur_adj=(pc.adjusted_pa if side=='batting' else pc.adjusted_ip)))
pd.DataFrame(out).to_csv({str(fp)!r}, index=False)
"""
    subprocess.run([c.PY, "-c", code], check=True, cwd=str(c.ME_DIR))
    return pd.read_csv(fp)


def tier_table(df, tcol, ratio, short, label):
    rows = []
    for t in TIER_ORDER:
        g = df[df[tcol] == t]
        if len(g) == 0:
            rows.append({"version": label, "tier": t, "n": 0})
            continue
        rows.append({"version": label, "tier": t, "n": len(g),
                     "realized_pct_of_proj_mean": 100 * g[ratio].mean(),
                     "realized_pct_of_proj_median": 100 * g[ratio].median(),
                     "aggregate_pct": 100 * g["_act"].sum() / g["_proj"].sum(),
                     "share_below_75pct": 100 * g[short].mean(),
                     "share_zero": 100 * (g["_act"] <= 0).mean()})
    return rows


def run():
    out = {}
    allrows, aucrows, bucketrows = [], [], []
    for side in ("batting", "pitching"):
        vol = "pa" if side == "batting" else "ip"
        p = base.build(side)
        p = p[p["relevant"]].copy()
        cur = current_tiers(side)
        p = p.merge(cur, on="key", how="left")
        p["_proj"] = p[f"tool_{vol}"]
        p["_act"] = p[f"act_{vol}"]
        p["ratio"] = p["_act"] / p["_proj"]
        p["short"] = (p["ratio"] < 0.75).astype(int)
        allrows += [dict(side=side, **r) for r in tier_table(p, "pa_confidence_tier", "ratio", "short", "draftday")]
        allrows += [dict(side=side, **r) for r in tier_table(p, "cur_tier", "ratio", "short", "current")]
        for name, s in (("draftday confidence score", p["pa_confidence_score"]),
                        ("current confidence score", p["cur_score"]),
                        ("projected volume alone (baseline)", p["_proj"]),
                        ("current IL p_season (lower=safer)", -p["cur_p_season"])):
            m = s.notna()
            aucrows.append({"side": side, "predictor": name,
                            "auc_for_shortfall": roc_auc_score(p.loc[m, "short"], -s[m]),
                            "spearman_with_realized_ratio": c.spearman(s[m], p.loc[m, "ratio"])})
        # baseline: projected-volume quartiles
        p["vol_q"] = pd.qcut(p["_proj"], 4, labels=["Q1 lowest", "Q2", "Q3", "Q4 highest"])
        for qv, g in p.groupby("vol_q", observed=True):
            bucketrows.append({"side": side, "projected_volume_quartile": str(qv), "n": len(g),
                               "proj_range": f"{g['_proj'].min():.0f}-{g['_proj'].max():.0f}",
                               "aggregate_pct": 100 * g["_act"].sum() / g["_proj"].sum(),
                               "share_below_75pct": 100 * g["short"].mean()})
        out[side] = p
    t = pd.DataFrame(allrows)
    a = pd.DataFrame(aucrows)
    b = pd.DataFrame(bucketrows)
    c.save(t, "q4_tiers")
    c.save(a, "q4_auc")
    c.save(b, "q4_volume_quartile_baseline")
    print(t.to_string()); print(a.to_string()); print(b.to_string())
    return t, a, b


if __name__ == "__main__":
    run()
