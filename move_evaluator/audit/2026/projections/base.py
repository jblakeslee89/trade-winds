"""
base.py: assemble the preseason (draft-day) projection panel.

For each side, one row per player with:
  - each system's draft-day line (atc_*, steamer_*, zips_*, depthcharts_*)
  - tool_* : the tool's blend exactly as the draft-day code computed it
             (snapshot of code + data at 2ea832b, see draftday_dump.py)
  - fix_*  : the CURRENT blend code run on the same draft-day files (adds the
             July 2026 per-player coverage renormalization)
  - act_*  : final 2026 actuals (Fangraphs, filled from MLB Stats API below
             the Fangraphs 50 PA / 10 IP thresholds; absent from both = 0)
  - draft-day tool value (total_sgp, dollar_value), injury label, PA tier
  - relevant flag: top 300 hitters / 250 pitchers by draft-day total_sgp
    within the 22 AYRL-eligible MLB teams
"""
from __future__ import annotations

import subprocess
import sys
import warnings

import numpy as np
import pandas as pd

import common as c

warnings.filterwarnings("ignore")

N_REL = {"batting": 300, "pitching": 250}
BAT_STATS = ["pa", "ab", "h", "hr", "r", "rbi", "sb", "avg"]
PIT_STATS = ["ip", "w", "k", "sv", "era", "whip", "er", "h", "bb", "gs", "g"]


def ensure_draftday() -> None:
    out = c.CACHE / "draftday"
    if (out / "draft_values.csv").exists():
        return
    snap = c.snapshot_dir(c.DRAFT_SHA)
    subprocess.run([c.PY, str(c.AUDIT_DIR / "draftday_dump.py"), str(snap), str(out)],
                   check=True)


def current_code_blend(sha: str, side: str) -> pd.DataFrame:
    """Current projections.py run on the projection files committed at `sha`."""
    fp = c.CACHE / f"fixblend_{sha}_{side}.csv"
    if fp.exists():
        return pd.read_csv(fp, low_memory=False)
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
projections._CALIBRATION_DIR = Path('/nonexistent')
df = projections.get_blended_{'batting' if side == 'batting' else 'pitching'}()
df.to_csv({str(fp)!r}, index=False)
"""
    subprocess.run([c.PY, "-c", code], check=True)
    return pd.read_csv(fp, low_memory=False)


def _fg_to_key(sha: str, side: str) -> dict:
    m = {}
    for s in c.BAT_SYSTEMS:
        df = c.load_system(sha, s, side)
        for fg, k in zip(df["fgid"], df["key"]):
            if fg and fg not in m:
                m[fg] = k
    return m


def _tool_frame(df: pd.DataFrame, fgmap: dict, side: str, prefix: str) -> pd.DataFrame:
    df = df.copy()
    df["fgid"] = df["player_id"].map(c._fmt_id)
    df["key"] = df["fgid"].map(fgmap)
    df = df.dropna(subset=["key"]).drop_duplicates("key")
    stats = BAT_STATS if side == "batting" else PIT_STATS
    keep = {s: f"{prefix}_{s}" for s in stats if s in df.columns}
    out = df[["key"] + list(keep)].rename(columns=keep)
    if side == "batting" and f"{prefix}_h" not in out.columns:
        out[f"{prefix}_h"] = out[f"{prefix}_avg"] * out[f"{prefix}_ab"]
    return out


def build(side: str) -> pd.DataFrame:
    fp = c.CACHE / f"panel_{side}.pkl"
    if fp.exists():
        return pd.read_pickle(fp)
    ensure_draftday()
    stats = BAT_STATS if side == "batting" else PIT_STATS
    fgmap = _fg_to_key(c.DRAFT_SHA, side)

    # systems
    frames = {}
    meta = []
    for s in c.BAT_SYSTEMS:
        df = c.load_system(c.DRAFT_SHA, s, side)
        if side == "batting" and "h" not in df.columns:
            df["h"] = df["avg"] * df["ab"]
        frames[s] = df[["key"] + [x for x in stats if x in df.columns]].rename(
            columns={x: f"{s}_{x}" for x in stats})
        meta.append(df[["key", "mlbam", "name", "Team"] + (["ADP"] if "ADP" in df.columns else [])])
    meta = pd.concat(meta).drop_duplicates("key")
    panel = meta.rename(columns={"Team": "proj_team"})
    for s, f in frames.items():
        panel = panel.merge(f, on="key", how="left")

    # tool blends
    dd = pd.read_csv(c.CACHE / "draftday" / f"blend_{side}.csv", low_memory=False)
    panel = panel.merge(_tool_frame(dd, fgmap, side, "tool"), on="key", how="left")
    fx = current_code_blend(c.DRAFT_SHA, side)
    panel = panel.merge(_tool_frame(fx, fgmap, side, "fix"), on="key", how="left")

    # draft-day values, injury label, PA tier
    dv = pd.read_csv(c.CACHE / "draftday" / "draft_values.csv")
    dv = dv[dv["side"] == side].copy()
    dv["fgid"] = dv["player_id"].map(c._fmt_id)
    dv["key"] = dv["fgid"].map(fgmap)
    dv = dv.dropna(subset=["key"]).drop_duplicates("key")
    dvk = dv[["key", "position", "total_sgp", "dollar_value", "injury_risk_score",
              "injury_risk_label", "pa_confidence_score", "pa_confidence_tier"]]
    panel = panel.merge(dvk, on="key", how="left")
    panel["eligible"] = panel["proj_team"].isin(c.ELIGIBLE)
    rank = panel.loc[panel["total_sgp"].notna()].sort_values("total_sgp", ascending=False)
    rel_keys = set(rank["key"].head(N_REL[side]))
    panel["relevant"] = panel["key"].isin(rel_keys)
    panel["value_rank"] = panel["key"].map({k: i + 1 for i, k in enumerate(rank["key"])})

    # actuals
    act = c.final_actuals(side)
    acols = [x for x in stats if x in act.columns]
    a = act[["key", "Team", "src"] + acols].rename(
        columns={x: f"act_{x}" for x in acols})
    a = a.rename(columns={"Team": "act_team", "src": "act_src"})
    panel = panel.merge(a, on="key", how="left")
    panel["act_src"] = panel["act_src"].fillna("none")
    vol = "pa" if side == "batting" else "ip"
    zero_cols = [f"act_{x}" for x in acols if x not in ("avg", "era", "whip")]
    panel[zero_cols] = panel[zero_cols].fillna(0.0)
    panel.to_pickle(fp)
    return panel


if __name__ == "__main__":
    for side in ("batting", "pitching"):
        p = build(side)
        r = p[p["relevant"]]
        print(side, len(p), "relevant", len(r), "act source:", r["act_src"].value_counts().to_dict())
