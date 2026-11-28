"""Swap verdict rules re-scored on the 145 league swaps of 2026, with bootstrap
intervals, a leave-one-team-out choice of the pace weight, splits by date and
team, and a check of how often the injury / sent-down flag fires.

Run: /opt/anaconda3/bin/python3 swap_rules.py
Read-only: prints to the terminal and writes nothing.
"""
from pathlib import Path
AUDIT = Path(__file__).resolve().parents[1]      # audit/2026
ME = AUDIT.parents[1]                            # move_evaluator
import warnings; warnings.filterwarnings('ignore')
import numpy as np, pandas as pd
from scipy.stats import spearmanr
f = pd.read_csv(AUDIT / "decisions" / "swap_rule" / "swap_features.csv", parse_dates=["date"])
print("rows", len(f), "| cols with NaN:", {c:int(f[c].isna().sum()) for c in ["est_ros_in","est_ros_out","ytd_pace_in","ytd_pace_out","realized_delta","est_ros_delta","ytd_delta"]})
print("inactive share (status or low use):", ((f.status_out.fillna("")!="") ).mean().round(3))
g = f.dropna(subset=["est_ros_in","est_ros_out","ytd_pace_in","ytd_pace_out","realized_delta"]).copy()
print("complete rows", len(g))
rng = np.random.default_rng(7)
def stats(est, y, thr=0.25):
    m = np.abs(y) >= thr
    acc = (np.sign(est[m]) == np.sign(y[m])).mean()
    rho = spearmanr(est, y).statistic
    return acc, rho, int(m.sum())
def boot(est, y, B=4000):
    n=len(y); accs=[]; rhos=[]
    for _ in range(B):
        i = rng.integers(0,n,n)
        a,r,_ = stats(est[i], y[i]); accs.append(a); rhos.append(r)
    return np.nanpercentile(accs,[5,95]), np.nanpercentile(rhos,[5,95])
y = g.realized_delta.values
rules = {
 "ROS projection only": (g.est_ros_in - g.est_ros_out).values,
 "YTD pace only": (g.ytd_pace_in - g.ytd_pace_out).values,
}
for w in (0.25, 0.5, 0.75):
    rules[f"fixed blend w={w}"] = ((1-w)*g.est_ros_in + w*g.ytd_pace_in - ((1-w)*g.est_ros_out + w*g.ytd_pace_out)).values
# coin flip / always-yes
rules["always 'add beats drop'"] = np.ones(len(g))
print(f"\n{'rule':32s} n   sign  [90% CI]        rho   [90% CI]")
for k,e in rules.items():
    a,r,n = stats(e,y); (alo,ahi),(rlo,rhi) = boot(e,y)
    print(f"{k:32s} {n:3d} {a:.3f} [{alo:.2f},{ahi:.2f}]  {r:+.3f} [{rlo:+.2f},{rhi:+.2f}]")
# paired bootstrap: blend 0.5 vs pace-only and vs ROS-only, on sign accuracy
def paired(e1,e2,B=4000):
    n=len(y); d=[]; dr=[]
    for _ in range(B):
        i=rng.integers(0,n,n)
        a1,r1,_=stats(e1[i],y[i]); a2,r2,_=stats(e2[i],y[i]); d.append(a1-a2); dr.append(r1-r2)
    d=np.array(d); dr=np.array(dr)
    return (d>0).mean(), np.percentile(d,[5,95]), (dr>0).mean(), np.percentile(dr,[5,95])
for a,b in [("fixed blend w=0.5","ROS projection only"),("fixed blend w=0.5","YTD pace only"),("YTD pace only","ROS projection only")]:
    p,ci,pr,cir = paired(rules[a],rules[b])
    print(f"\n{a} vs {b}: P(sign acc higher)={p:.2f}, diff CI [{ci[0]:+.2f},{ci[1]:+.2f}]; P(rho higher)={pr:.2f}, diff CI [{cir[0]:+.2f},{cir[1]:+.2f}]")
# leave-one-team-out choice of w by rho
print("\nLeave-one-team-out: choose w on 11 teams, score on the held-out team")
ws=np.linspace(0,1,11); preds=np.zeros(len(g)); chosen=[]
for t in g.team.unique():
    tr=(g.team!=t).values; te=~tr
    best=max(ws,key=lambda w: spearmanr(((1-w)*g.est_ros_in+w*g.ytd_pace_in-((1-w)*g.est_ros_out+w*g.ytd_pace_out))[tr], y[tr]).statistic)
    chosen.append(round(float(best),1))
    preds[te]=((1-best)*g.est_ros_in+best*g.ytd_pace_in-((1-best)*g.est_ros_out+best*g.ytd_pace_out))[te]
print(" chosen w per fold:", chosen); a,r,n=stats(preds,y); print(f" out-of-fold sign={a:.3f} rho={r:+.3f}")
# by period
g["early"]=g.date<pd.Timestamp("2026-06-01")
for lab,m in [("before Jun 1",g.early.values),("Jun 1 on",~g.early.values)]:
    print(f"\n{lab}: n={m.sum()}")
    for k in ["ROS projection only","YTD pace only","fixed blend w=0.5"]:
        a,r,n=stats(rules[k][m],y[m]); print(f"  {k:24s} n={n:3d} sign={a:.3f} rho={r:+.3f}")
# Trade Winds vs rest
for lab,m in [("Trade Winds",(g.team=="Trade Winds").values),("other 11 teams",(g.team!="Trade Winds").values)]:
    print(f"\n{lab}: n={m.sum()}")
    for k in ["ROS projection only","YTD pace only","fixed blend w=0.5"]:
        a,r,n=stats(rules[k][m],y[m]); print(f"  {k:24s} n={n:3d} sign={a:.3f} rho={r:+.3f}")
# base rate: share of swaps where added player beat dropped
m=np.abs(y)>=0.25; print("\nshare of swaps where the added player really was better:", (y[m]>0).mean().round(3), "n", m.sum())
print("mean bias: est in", g.est_ros_in.mean().round(2), "real in", g.realized_in.mean().round(2), "| est out", g.est_ros_out.mean().round(2), "real out", g.realized_out.mean().round(2))

print('\n' + '=' * 70 + '\n')
import numpy as np, pandas as pd
from scipy.stats import spearmanr
f = pd.read_csv(AUDIT / "decisions" / "swap_rule" / "swap_features.csv", parse_dates=["date"])
g = f.dropna(subset=["est_ros_out"]).copy()
y = g.realized_delta.values
print("=== after-the-fact cause for the dropped player vs flag knowable on the day ===")
g["flag"] = g.status_out.fillna("")
side_out = g.out_side.fillna(g.side)
g["low_use"] = np.where(side_out=="batting", g.use14_out<10, g.use14_out<2)
t = g.groupby(g.miss_cause_out.fillna("(none)")).agg(n=("flag","size"), il_or_down_flag=("flag",lambda s:(s!="").sum()), low_use_14d=("low_use","sum"), est_out=("est_ros_out","mean"), real_out=("realized_out","mean")).round(2)
print(t.to_string())
print("\nlow recent use (hitter <10 PA / pitcher <2 IP in last 14d):", int(g.low_use.sum()), "of", len(g))
for lab,m in [("low recent use",g.low_use.values),("normal recent use",~g.low_use.values)]:
    print(f"  dropped player, {lab}: n={m.sum()} projected {g.est_ros_out[m].mean():.2f} SGP, delivered {g.realized_out[m].mean():.2f}")
# recent-usage scaling of the dropped player's projection: out * min(1, use14/expected)
exp_use = np.where(side_out=="batting", 45.0, 8.0)   # ~ regular: 45 PA or 8 IP per 14 days
ratio = np.clip(g.use14_out/exp_use, 0, 1)
exp_in = np.where(g.side=="batting", 45.0, 8.0); ratio_in=np.clip(g.use14_in/exp_in,0,1)
def stats(est, yy, thr=0.25):
    m=np.abs(yy)>=thr; return (np.sign(est[m])==np.sign(yy[m])).mean(), spearmanr(est,yy).statistic, int(m.sum())
rules = {
 "ROS only": g.est_ros_in-g.est_ros_out,
 "pace only": g.ytd_pace_in-g.ytd_pace_out,
 "50/50 blend (shipped)": 0.5*(g.est_ros_in+g.ytd_pace_in)-0.5*(g.est_ros_out+g.ytd_pace_out),
 "ROS, dropped scaled by 14d use": g.est_ros_in-g.est_ros_out*ratio,
 "ROS, both scaled by 14d use": g.est_ros_in*ratio_in-g.est_ros_out*ratio,
 "ROS + 0.75 (flat lean to the add)": g.est_ros_in-g.est_ros_out+0.75,
 "blend + 0.75": 0.5*(g.est_ros_in+g.ytd_pace_in)-0.5*(g.est_ros_out+g.ytd_pace_out)+0.75,
 "always add": pd.Series(np.ones(len(g)),index=g.index),
}
print("\n=== rules on", len(g), "league swaps ===")
for k,e in rules.items():
    a,r,n=stats(e.values,y); print(f"  {k:36s} sign={a:.3f} rho={r if r==r else float('nan'):+.3f}")
# How well does each rule find the bad swaps? Among swaps the rule calls a loss, how many were?
print("\n=== when the rule says 'loss' (est < -0.3) ===")
m=np.abs(y)>=0.25
for k in ["ROS only","pace only","50/50 blend (shipped)","ROS, both scaled by 14d use"]:
    e=rules[k].values; call=(e<=-0.3)&m; ok=(e>=0.3)&m
    print(f"  {k:30s} says loss on {call.sum():3d}; really a loss {(y[call]<0).mean():.2f} | says gain on {ok.sum():3d}; really a gain {(y[ok]>0).mean():.2f}")
print("  base rate of real losses:", (y[m]<0).mean().round(3))
# linear calibration, leave-one-team-out
import numpy.linalg as la
X=np.c_[np.ones(len(g)), g.est_ros_in, -g.est_ros_out, g.ytd_pace_in, -g.ytd_pace_out]
pred=np.zeros(len(g))
for t in g.team.unique():
    tr=(g.team!=t).values
    b=la.lstsq(X[tr],y[tr],rcond=None)[0]; pred[~tr]=X[~tr]@b
b=la.lstsq(X,y,rcond=None)[0]
print("\nOLS realized_delta ~ 1 + ros_in - ros_out + pace_in - pace_out; coefs:", np.round(b,2))
a,r,n=stats(pred,y); print(f"  leave-one-team-out: sign={a:.3f} rho={r:+.3f}  R2={1-((y-pred)**2).sum()/((y-y.mean())**2).sum():.3f}")
print("  sd of realized swap delta:", y.std().round(2), "| mean:", y.mean().round(2), "| median:", np.median(y).round(2))
