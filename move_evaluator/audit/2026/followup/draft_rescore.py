"""Current draft values (after the October changes) scored against what players
returned in 2026, next to the draft-day values. In sample: the changes were
tuned on this same season.

Run: /opt/anaconda3/bin/python3 draft_rescore.py
Read-only: prints to the terminal and writes nothing.
"""
from pathlib import Path
AUDIT = Path(__file__).resolve().parents[1]      # audit/2026
ME = AUDIT.parents[1]                            # move_evaluator
import sys, warnings, numpy as np, pandas as pd
warnings.filterwarnings("ignore")
from scipy.stats import spearmanr
sys.path.insert(0, str(ME))
import draft_values as dv
new = dv.compute_draft_values(2026)
print("new values:", new.shape, "| sum $", round(new.dollar_value.clip(lower=0).sum()), "| cols:", [c for c in new.columns if "dollar" in c or "value" in c])
old = pd.read_csv(AUDIT / "valuation" / "player_values_2026.csv")
new["pid"] = new.player_id.astype(str); old["pid"] = old.player_id.astype(str)
m = old.merge(new[["pid","side","dollar_value","raw_dollar","forecast_value"]], on=["pid","side"], how="left")
print("matched", m.dollar_value.notna().sum(), "of", len(m))
m["dollar_value"] = m.dollar_value.fillna(0); m["raw_dollar"] = m.raw_dollar.fillna(0)
def score(d, col, real="real_sgp_dollar"):
    d = d.dropna(subset=[real])
    return round(spearmanr(d[col], d[real]).statistic,3), round(float((d[col]-d[real]).abs().mean()),2), round(float(np.sqrt(((d[col]-d[real])**2).mean())),2), len(d)
for lab, d in [("universe (tool or realized value > 0)", m[m.in_universe==True]), ("drafted players", m[m.drafted==True]),
               ("drafted hitters", m[(m.drafted==True)&(m.side=="batting")]), ("drafted pitchers", m[(m.drafted==True)&(m.side=="pitching")])]:
    print(f"\n{lab}: (Spearman, MAE $, RMSE $, n)")
    print("   draft-day value (old)      ", score(d,"tool_final"))
    print("   current code, before shrink", score(d,"raw_dollar"))
    print("   current code, bid value    ", score(d,"dollar_value"))
    print("   constant = mean realized   ", (None, round(float((d.real_sgp_dollar-d.real_sgp_dollar.mean()).abs().mean()),2)))
# calibration by old-value band
d = m[(m.drafted==True)].copy()
d["band"] = pd.cut(d.tool_final, [-1,5,10,20,30,100], labels=["$0-5","$6-10","$11-20","$21-30","$31+"])
print("\nDrafted players by draft-day value band: mean old value, new bid value, realized $")
print(d.groupby(["side","band"],observed=True).agg(n=("tool_final","size"), old=("tool_final","mean"), new=("dollar_value","mean"), realized=("real_sgp_dollar","mean")).round(1).to_string())
# slope of realized on value
for col in ["tool_final","dollar_value"]:
    dd = m[m.drafted==True]; b = np.polyfit(dd[col], dd.real_sgp_dollar, 1); print(f"slope of realized on {col}: {b[0]:.2f} (1.0 = well calibrated), intercept {b[1]:.1f}")
top = m.sort_values("tool_final", ascending=False).head(12)[["player_name","tool_final","dollar_value","forecast_value","real_sgp_dollar"]].round(1)
print("\nTop 12 by draft-day value:\n", top.to_string(index=False))
