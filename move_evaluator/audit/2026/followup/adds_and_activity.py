"""A. How much of the tool's estimate for an added player shows up in what he
   went on to produce (2026 league adds).
B. Manager activity over six seasons: persistence and relation to points.
C. Winning bid sizes by year.

Run: /opt/anaconda3/bin/python3 adds_and_activity.py
Read-only: prints to the terminal and writes nothing.
"""
from pathlib import Path
AUDIT = Path(__file__).resolve().parents[1]      # audit/2026
ME = AUDIT.parents[1]                            # move_evaluator
import warnings; warnings.filterwarnings('ignore')
import json, numpy as np, pandas as pd
from scipy.stats import spearmanr, pearsonr
a = pd.read_csv(f"{ME}/audit/2026/decisions/tables/all_adds_scored.csv", parse_dates=["date"])
print("=== A. How much of the tool's estimate for an ADDED player shows up (slope of realized on estimated) ===")
def slope(d, x, y="realized_in"):
    d = d.dropna(subset=[x,y]); 
    if len(d)<10: return None
    b = np.polyfit(d[x], d[y], 1); r = pearsonr(d[x], d[y])[0]; rho = spearmanr(d[x], d[y]).statistic
    return len(d), round(b[0],2), round(b[1],2), round(r,2), round(rho,2)
for lab, m in [("all adds", a.date==a.date), ("before Jun 1", a.date<"2026-06-01"), ("Jun 1 on", a.date>="2026-06-01"),
               ("paid adds (bid>0)", a.bid>0), ("paid, before Jun 1", (a.bid>0)&(a.date<"2026-06-01")), ("bid>=5", a.bid>=5)]:
    print(f"  {lab:22s} ROS est: n,slope,intercept,r,rho = {slope(a[m],'est_ros_in')}   pace: {slope(a[m],'ytd_pace_in')}")
# note: est_ros_in for early adds is a near-full-season number, realized is ROS from add date over tenure? check scale
print("  means: est_ros_in", round(a.est_ros_in.mean(),2), "realized_in", round(a.realized_in.mean(),2))
e = a[a.date<"2026-06-01"]; print("  early: est", round(e.est_ros_in.mean(),2), "real", round(e.realized_in.mean(),2), "| sd est", round(e.est_ros_in.std(),2), "sd real", round(e.realized_in.std(),2))
# top-decile estimates: realized
for lab,d in [("before Jun 1", a[a.date<"2026-06-01"]), ("Jun 1 on", a[a.date>="2026-06-01"])]:
    d=d.dropna(subset=["est_ros_in"]).copy(); d["q"]=pd.qcut(d.est_ros_in,4,labels=["Q1 low","Q2","Q3","Q4 high"])
    print(f"  {lab}: by quartile of tool estimate ->", d.groupby("q",observed=True).agg(n=("est_ros_in","size"),est=("est_ros_in","mean"),real=("realized_in","mean")).round(2).to_dict("index"))

print("\n=== B. Manager activity, 2021-2026 ===")
rows=[]
for yr in range(2021,2027):
    tx = json.load(open(f"{ME}/data/league_history/transactions_{yr}.json"))
    st = json.load(open(f"{ME}/data/league_history/standings_{yr}.json"))
    pts = {s["team"]: float(s["total_pts"]) for s in st["standings"]}
    n_t = len(pts)
    for t in tx:
        d = pd.Timestamp(t["date_dt"]); 
        adds = sum(1 for p in t.get("players",[]) if p.get("action_type")=="Add")
        units = sum((p.get("units_bid") or 0) for p in t.get("players",[]) if p.get("action_type")=="Add")
        rows.append(dict(year=yr, team=t["team"], date=d, adds=adds, units=units, cost=t.get("cost") or 0))
    for tm,p in pts.items(): rows.append(dict(year=yr, team=tm, date=pd.NaT, adds=0, units=0, cost=0, pts=p, n_teams=n_t))
df = pd.DataFrame(rows)
pts = df.dropna(subset=["pts"]).set_index(["year","team"])[["pts","n_teams"]]
tx = df[df.pts.isna()].copy()
tx["half"] = np.where((tx.date.dt.month<7), "H1", "H2")
tx["early"] = np.where((tx.date.dt.month<6), "to_May", "Jun_on")
g = tx.groupby(["year","team","half"]).adds.sum().unstack(fill_value=0)
g2 = tx.groupby(["year","team","early"]).adds.sum().unstack(fill_value=0)
m = g.join(g2).join(pts, how="inner")
m["pts_z"] = m.groupby("year").pts.transform(lambda s:(s-s.mean())/s.std())
for c in ["H1","H2","to_May","Jun_on"]: m[c+"_z"] = m.groupby("year")[c].transform(lambda s:(s-s.mean())/s.std())
print("team-seasons:", len(m), "| teams per year:", m.groupby("year").size().to_dict())
print("adds per team-season: mean", round(float(m[["H1","H2"]].sum(1).mean()),1), "sd", round(float(m[["H1","H2"]].sum(1).std()),1))
print("within-season persistence: adds through June vs July on, Spearman (z within year):", round(spearmanr(m.H1_z,m.H2_z).statistic,2))
print("  through May vs June on:", round(spearmanr(m.to_May_z,m.Jun_on_z).statistic,2))
print("first-half adds vs final points (z):", round(spearmanr(m.H1_z,m.pts_z).statistic,2), "| second-half adds vs final points:", round(spearmanr(m.H2_z,m.pts_z).statistic,2))
by = m.groupby("year").apply(lambda d: pd.Series({"persist_H1_H2": spearmanr(d.H1,d.H2).statistic, "H1_vs_pts": spearmanr(d.H1,d.pts).statistic, "H2_vs_pts": spearmanr(d.H2,d.pts).statistic}), include_groups=False).round(2)
print(by.to_string())
# year-to-year persistence by team name
tot = m[["H1","H2"]].sum(1).rename("adds").reset_index(); tot["z"]=tot.groupby("year").adds.transform(lambda s:(s-s.mean())/s.std())
w = tot.pivot(index="team", columns="year", values="z")
pairs=[(w[y],w[y+1]) for y in range(2021,2026)]
xs=np.concatenate([p[0][p[0].notna()&p[1].notna()].values for p in pairs]); ys=np.concatenate([p[1][p[0].notna()&p[1].notna()].values for p in pairs])
print("year-to-year persistence of a team's activity rank (same team name, consecutive seasons): Spearman", round(spearmanr(xs,ys).statistic,2), "n", len(xs))
print("Trade Winds adds by year:", tot[tot.team=="Trade Winds"].set_index("year").adds.to_dict(), "| pts:", {y:float(pts.loc[(y,'Trade Winds'),'pts']) for y in range(2021,2027) if (y,'Trade Winds') in pts.index})
print("\n=== C. Paid bids by year ===")
b = pd.DataFrame([dict(year=yr, units=p["units_bid"], month=pd.Timestamp(t["date_dt"]).month) for yr in range(2021,2027) for t in json.load(open(f"{ME}/data/league_history/transactions_{yr}.json")) for p in t.get("players",[]) if p.get("action_type")=="Add" and p.get("units_bid")])
print(b.groupby("year").units.describe(percentiles=[.5,.75,.9]).round(1).to_string())
print("share of units spent by end of May, by year:", b.assign(e=b.month<=5).groupby("year").apply(lambda d:round(float(d.units[d.e].sum()/d.units.sum()),2), include_groups=False).to_dict())
