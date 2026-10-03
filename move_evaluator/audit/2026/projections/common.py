"""
common.py: shared helpers for the 2026 projection audit.

Everything here is read-only with respect to the main codebase. Historical
projection files are read from git history (git show / git archive) into
_cache/, and public MLB Stats API season and date-range totals are cached
under _cache/mlbapi/ so reruns are offline and deterministic.

Player identity: every frame is keyed on the MLBAM id ("mlbam"). Fangraphs
projection and actuals CSVs both carry xMLBAMID; the MLB Stats API uses the
same id. Fangraphs playerid is kept as a fallback key. Batting and pitching
frames are always separate, so Shohei Ohtani is two entities by construction.
"""
from __future__ import annotations

import io
import json
import subprocess
import tarfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

AUDIT_DIR = Path(__file__).resolve().parent
ME_DIR = AUDIT_DIR.parents[2]                 # .../move_evaluator
REPO_DIR = ME_DIR.parent
CACHE = AUDIT_DIR / "_cache"
TABLES = AUDIT_DIR / "tables"
CACHE.mkdir(exist_ok=True)
TABLES.mkdir(exist_ok=True)

PY = "/opt/anaconda3/bin/python3"

DRAFT_SHA = "2ea832b"        # 2026-03-22 draft-day projections + code
FINAL_SHA = "136ba00"        # 2026-10-02 final actuals

SEASON_START = "2026-03-25"
SEASON_END = "2026-09-28"

ELIGIBLE = frozenset({
    "HOU", "ATH", "TOR", "ATL", "MIL", "CHC", "ARI", "LAD", "SFG", "SEA", "NYM",
    "BAL", "SDP", "PHI", "PIT", "TBR", "CIN", "BOS", "KCR", "DET", "MIN", "NYY",
})

# AYRL SGP denominators (data/league_history/sgp_denominators.json, 2021-2025)
SGP = json.loads((ME_DIR / "data/league_history/sgp_denominators.json").read_text())["denominators"]
TEAM_AB, TEAM_IP = 5500.0, 1440.0
BASE_AVG, BASE_ERA, BASE_WHIP = 0.255, 3.90, 1.22


# ---------------------------------------------------------------------------
# git access
# ---------------------------------------------------------------------------

def git_show(sha: str, relpath: str) -> str:
    out = subprocess.run(["git", "show", f"{sha}:move_evaluator/{relpath}"],
                         cwd=ME_DIR, capture_output=True, text=True)
    if out.returncode != 0:
        raise FileNotFoundError(f"{sha}:{relpath}")
    return out.stdout


def git_csv(sha: str, relpath: str) -> pd.DataFrame:
    return pd.read_csv(io.StringIO(git_show(sha, relpath)), low_memory=False)


def snapshot_dir(sha: str) -> Path:
    """Full move_evaluator tree (code + data) at a commit, extracted once."""
    dest = CACHE / f"snap_{sha}"
    me = dest / "move_evaluator"
    if not me.exists():
        dest.mkdir(parents=True, exist_ok=True)
        tar = subprocess.run(["git", "archive", sha, "move_evaluator"],
                             cwd=REPO_DIR, capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
            tf.extractall(dest)
    return me


# ---------------------------------------------------------------------------
# ids
# ---------------------------------------------------------------------------

def _fmt_id(v) -> str:
    if pd.isna(v):
        return ""
    if isinstance(v, (float, np.floating)):
        return str(int(v)) if float(v).is_integer() else str(v)
    s = str(v).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return "" if s.lower() in ("nan", "none") else s


def add_keys(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["mlbam"] = df["xMLBAMID"].map(_fmt_id) if "xMLBAMID" in df.columns else ""
    df["fgid"] = df["playerid"].map(_fmt_id) if "playerid" in df.columns else ""
    df["key"] = np.where(df["mlbam"] != "", "m" + df["mlbam"], "f" + df["fgid"])
    if "PlayerName" in df.columns:
        df["name"] = df["PlayerName"]
    elif "Name" in df.columns:
        df["name"] = df["Name"]
    return df


# ---------------------------------------------------------------------------
# projections
# ---------------------------------------------------------------------------

BAT_SYSTEMS = ["atc", "steamer", "zips", "depthcharts"]


def load_system(sha: str, system: str, side: str) -> pd.DataFrame:
    """One projection system at a commit, normalized to lowercase stat names."""
    df = add_keys(git_csv(sha, f"data/projections/{system}_{side}.csv"))
    df = df.drop_duplicates("key")
    if side == "batting":
        cols = {"PA": "pa", "AB": "ab", "H": "h", "HR": "hr", "R": "r", "RBI": "rbi",
                "SB": "sb", "AVG": "avg", "G": "g"}
    else:
        cols = {"IP": "ip", "W": "w", "SO": "k", "SV": "sv", "ERA": "era", "WHIP": "whip",
                "ER": "er", "H": "h", "BB": "bb", "GS": "gs", "G": "g", "HLD": "hld"}
    keep = ["key", "mlbam", "fgid", "name", "Team"] + [c for c in cols if c in df.columns]
    if "ADP" in df.columns:
        keep.append("ADP")
    out = df[keep].rename(columns=cols)
    for c in cols.values():
        if c in out.columns:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    return out


# ---------------------------------------------------------------------------
# actuals
# ---------------------------------------------------------------------------

def _ip_from_outs(outs) -> float:
    return float(outs) / 3.0


def mlbapi_range(group: str, start: str, end: str, season: int = 2026) -> pd.DataFrame:
    """
    MLB Stats API byDateRange totals for every player (public, no auth),
    cached to _cache/mlbapi/{group}_{start}_{end}.json. Traded players come
    back as one combined split.
    """
    d = CACHE / "mlbapi"
    d.mkdir(exist_ok=True)
    fp = d / f"{group}_{start}_{end}.json" if season == 2026 else d / f"{group}_{season}_{start}_{end}.json"
    if not fp.exists():
        import requests
        url = "https://statsapi.mlb.com/api/v1/stats"
        params = {"stats": "byDateRange", "group": group, "startDate": start,
                  "endDate": end, "sportId": 1, "playerPool": "ALL",
                  "limit": 5000, "season": season}
        r = requests.get(url, params=params, timeout=60)
        r.raise_for_status()
        fp.write_text(r.text)
        time.sleep(0.3)
    js = json.loads(fp.read_text())
    rows = []
    for s in js["stats"][0]["splits"]:
        st = s["stat"]
        row = {"mlbam": str(s["player"]["id"]), "name": s["player"]["fullName"],
               "team_api": (s.get("team") or {}).get("name", ""), "num_teams": s.get("numTeams", 1)}
        if group == "hitting":
            row.update(pa=st["plateAppearances"], ab=st["atBats"], h=st["hits"],
                       hr=st["homeRuns"], r=st["runs"], rbi=st["rbi"],
                       sb=st["stolenBases"], g=st["gamesPlayed"])
        else:
            row.update(ip=_ip_from_outs(st.get("outs", 0)), w=st["wins"],
                       k=st["strikeOuts"], sv=st["saves"], er=st["earnedRuns"],
                       h=st["hits"], bb=st["baseOnBalls"],
                       gs=st["gamesStarted"], g=st["gamesPitched"], hld=st.get("holds", 0))
        rows.append(row)
    df = pd.DataFrame(rows)
    df["key"] = "m" + df["mlbam"]
    return df.drop_duplicates("key")


def ytd(side: str, end: str) -> pd.DataFrame:
    """Season-to-date MLB totals through `end` (inclusive)."""
    return mlbapi_range("hitting" if side == "batting" else "pitching", "2026-03-01", end)


def final_actuals(side: str) -> pd.DataFrame:
    """
    Final 2026 actuals. Primary source: Fangraphs full-season CSVs at the
    audit baseline commit (min 50 PA / 10 IP). Players below those
    thresholds are filled from MLB Stats API full-season totals, so a
    projected player who barely played gets his real small line instead of
    a guessed zero. A projected player absent from both sources is treated
    as zero playing time by the callers (he did not appear in MLB).
    """
    if side == "batting":
        fg = add_keys(git_csv(FINAL_SHA, "data/actuals/batting_2026.csv"))
        cols = {"PA": "pa", "AB": "ab", "H": "h", "HR": "hr", "R": "r", "RBI": "rbi",
                "SB": "sb", "G": "g"}
    else:
        fg = add_keys(git_csv(FINAL_SHA, "data/actuals/pitching_2026.csv"))
        cols = {"IP": "ip", "W": "w", "SO": "k", "SV": "sv", "ER": "er", "H": "h",
                "BB": "bb", "GS": "gs", "G": "g"}
    fg = fg[["key", "mlbam", "name", "Team", "Age"] + list(cols)].rename(columns=cols)
    # Fangraphs actuals carry IP as true decimals (174.667), no conversion.
    fg["src"] = "fangraphs"
    api = ytd(side, SEASON_END)
    api = api[~api["key"].isin(fg["key"])].copy()
    api["src"] = "mlbapi"
    api = api.rename(columns={"team_api": "Team"})
    out = pd.concat([fg, api], ignore_index=True, sort=False)
    out = out.drop_duplicates("key")
    if side == "batting":
        out["avg"] = np.where(out["ab"] > 0, out["h"] / out["ab"], np.nan)
    else:
        out["era"] = np.where(out["ip"] > 0, out["er"] * 9 / out["ip"], np.nan)
        out["whip"] = np.where(out["ip"] > 0, (out["h"] + out["bb"]) / out["ip"], np.nan)
    return out


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------

def rmse(a, b, w=None):
    a, b = np.asarray(a, float), np.asarray(b, float)
    m = ~(np.isnan(a) | np.isnan(b))
    if w is None:
        return float(np.sqrt(np.mean((a[m] - b[m]) ** 2))) if m.any() else np.nan
    w = np.asarray(w, float)
    m &= ~np.isnan(w) & (w > 0)
    return float(np.sqrt(np.sum(w[m] * (a[m] - b[m]) ** 2) / np.sum(w[m]))) if m.any() else np.nan


def mae(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    m = ~(np.isnan(a) | np.isnan(b))
    return float(np.mean(np.abs(a[m] - b[m]))) if m.any() else np.nan


def bias(a, b, w=None):
    a, b = np.asarray(a, float), np.asarray(b, float)
    m = ~(np.isnan(a) | np.isnan(b))
    if w is None:
        return float(np.mean(a[m] - b[m]))
    w = np.asarray(w, float)
    m &= ~np.isnan(w) & (w > 0)
    return float(np.sum(w[m] * (a[m] - b[m])) / np.sum(w[m]))


def spearman(a, b):
    s = pd.DataFrame({"a": a, "b": b}).dropna()
    if len(s) < 5:
        return np.nan
    return float(s["a"].rank().corr(s["b"].rank()))


def bat_sgp(df: pd.DataFrame) -> pd.Series:
    """Simple AYRL-weighted hitter value in standings-gain points."""
    h = df["h"] if "h" in df.columns else df["avg"] * df["ab"]
    avg_part = (h - BASE_AVG * df["ab"]) / TEAM_AB / SGP["avg"]
    return (df["hr"] / SGP["hr"] + df["r"] / SGP["r"] + df["rbi"] / SGP["rbi"]
            + df["sb"] / SGP["sb"] + avg_part.fillna(0))


def pit_sgp(df: pd.DataFrame) -> pd.Series:
    era_part = ((BASE_ERA - df["era"]) * df["ip"] / TEAM_IP / SGP["era"]).fillna(0)
    whip_part = ((BASE_WHIP - df["whip"]) * df["ip"] / TEAM_IP / SGP["whip"]).fillna(0)
    return (df["w"] / SGP["w"] + df["k"] / SGP["k"] + df["sv"] / SGP["sv"]
            + era_part + whip_part)


def md_table(df: pd.DataFrame, floatfmt: str = "{:.3g}") -> str:
    """Render a DataFrame as a GitHub markdown table."""
    def f(v):
        if isinstance(v, (float, np.floating)):
            if np.isnan(v):
                return ""
            av = abs(v)
            if av >= 100:
                return f"{v:.0f}"
            if av >= 10:
                return f"{v:.1f}"
            if av >= 1:
                return f"{v:.2f}"
            return f"{v:.3f}"
        return str(v)
    cols = list(df.columns)
    lines = ["| " + " | ".join(str(c) for c in cols) + " |",
             "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(f(r[c]) for c in cols) + " |")
    return "\n".join(lines)


def save(df: pd.DataFrame, name: str) -> None:
    df.to_csv(TABLES / f"{name}.csv", index=False)
    (TABLES / f"{name}.md").write_text(md_table(df) + "\n")
