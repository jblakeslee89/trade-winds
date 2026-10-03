"""Input loading for the 2026 valuation audit.

Everything here is read-only with respect to the project: draft-day code and
data are pulled from git (commit 05fa1c6, the last commit before the
2026-03-28 auction) into a cache folder, and current data files are read in
place.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ME = HERE.parents[2]                      # move_evaluator/
REPO = ME.parent
CACHE = HERE / "_cache"
SNAP_COMMIT = "05fa1c6"                   # 2026-03-23, cheat sheet with Mkt$
PROJ_COMMIT = "2ea832b"                   # 2026-03-22, projections refresh
NFBC_PRESEASON = Path("/Users/johnpb89/Claude Projects/Trade Winds/move_evaluator/"
                      "data/nfbc_adp/nfbc_adp_2026-03-23.csv")  # gitignored; main checkout

ELIGIBLE_2026 = {"HOU", "ATH", "TOR", "ATL", "MIL", "CHC", "ARI", "LAD", "SFG", "SEA",
                 "NYM", "BAL", "SDP", "PHI", "PIT", "TBR", "CIN", "BOS", "KCR", "DET",
                 "MIN", "NYY"}
CBS_TO_FG = {"KC": "KCR", "SD": "SDP", "SF": "SFG", "TB": "TBR", "WAS": "WSN",
             "CWS": "CHW", "OAK": "ATH"}

N_TEAMS = 12
BUDGET = 260
HIT_SPOTS, PIT_SPOTS = 14, 9


def norm(s) -> str:
    s = re.sub(r"\s*\((Batter|Pitcher)\)", "", str(s))
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = s.replace(".", "").replace("'", "").replace("-", " ")
    s = re.sub(r"\s+(jr|sr|ii|iii)$", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# Draft-day snapshot
# ---------------------------------------------------------------------------

def build_snapshot(force: bool = False) -> Path:
    """Extract commit 05fa1c6 and run snapshot_runner.py inside it."""
    out = CACHE / "snapshot_out"
    if (out / "preseason_values_2026.csv").exists() and not force:
        return out
    snap = CACHE / "snap"
    if snap.exists():
        shutil.rmtree(snap)
    snap.mkdir(parents=True)
    arch = subprocess.run(["git", "-C", str(REPO), "archive", SNAP_COMMIT, "move_evaluator"],
                          check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(snap)], input=arch, check=True)
    me = snap / "move_evaluator"
    (me / "data" / "nfbc_adp").mkdir(parents=True, exist_ok=True)
    if NFBC_PRESEASON.exists():
        shutil.copy(NFBC_PRESEASON, me / "data" / "nfbc_adp" / NFBC_PRESEASON.name)
    subprocess.run([sys.executable, str(HERE / "snapshot_runner.py"), str(out)],
                   cwd=me, check=True, capture_output=True)
    return out


def load_preseason() -> dict:
    out = build_snapshot()
    vals = pd.read_csv(out / "preseason_values_2026.csv")
    vals["player_id"] = vals["player_id"].astype(str)
    bat = pd.read_csv(out / "blended_batting_2026-03-22.csv", low_memory=False)
    pit = pd.read_csv(out / "blended_pitching_2026-03-22.csv", low_memory=False)
    for d in (bat, pit):
        d["player_id"] = d["player_id"].astype(str)
    return {
        "values": vals, "bat": bat, "pit": pit,
        "baselines": json.loads((out / "rate_baselines_preseason.json").read_text()),
        "denoms": json.loads((out / "denominators_preseason.json").read_text()),
    }


def load_cheat_sheet() -> pd.DataFrame:
    """Draft-day cheat sheet (git version at 05fa1c6)."""
    p = CACHE / "cheat_sheet_2026_draftday.xlsx"
    if not p.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        blob = subprocess.run(
            ["git", "-C", str(REPO), "show",
             f"{SNAP_COMMIT}:move_evaluator/data/draft_log/cheat_sheet_2026.xlsx"],
            check=True, capture_output=True).stdout
        p.write_bytes(blob)
    frames = []
    for sheet, side in (("Hitters", "batting"), ("Pitchers", "pitching")):
        d = pd.read_excel(p, sheet_name=sheet, header=1)
        d["side"] = side
        frames.append(d)
    cs = pd.concat(frames, ignore_index=True)
    cs["k"] = cs["Player"].map(norm)
    return cs


def load_nfbc() -> pd.DataFrame:
    if not NFBC_PRESEASON.exists():
        return pd.DataFrame()
    d = pd.read_csv(NFBC_PRESEASON)
    d["k"] = d["player"].map(norm)
    return d


# ---------------------------------------------------------------------------
# Actuals, standings, draft data
# ---------------------------------------------------------------------------

def load_actuals() -> tuple[pd.DataFrame, pd.DataFrame]:
    b = pd.read_csv(ME / "data" / "actuals" / "batting_2026.csv", low_memory=False)
    p = pd.read_csv(ME / "data" / "actuals" / "pitching_2026.csv", low_memory=False)
    b = b.rename(columns={"Name": "player_name", "Team": "team", "PA": "pa", "AB": "ab",
                          "H": "h", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
                          "AVG": "avg", "playerid": "player_id"})
    p = p.rename(columns={"Name": "player_name", "Team": "team", "IP": "ip", "W": "w",
                          "SO": "k", "SV": "sv", "ER": "er", "H": "h", "BB": "bb",
                          "ERA": "era", "WHIP": "whip", "GS": "gs", "G": "g",
                          "playerid": "player_id"})
    for d in (b, p):
        d["player_id"] = d["player_id"].astype(str)
        d["k_name"] = d["player_name"].map(norm)
    b = b[["player_id", "player_name", "k_name", "team", "pa", "ab", "h", "hr", "r",
           "rbi", "sb", "avg"]].copy()
    p = p[["player_id", "player_name", "k_name", "team", "ip", "w", "k", "sv", "er", "h",
           "bb", "era", "whip", "gs", "g"]].copy()
    return b, p


def load_standings(year: int) -> dict:
    return json.loads((ME / "data" / "league_history" / f"standings_{year}.json").read_text())


CBS_CATS = {"BA": "avg", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
            "ERA": "era", "WHIP": "whip", "W": "w", "K": "k", "S": "sv"}


def standings_table(year: int) -> pd.DataFrame:
    """Team x category totals plus final points."""
    s = load_standings(year)
    rows = {}
    for cbs, cat in CBS_CATS.items():
        for team, v in s["categories"][cbs]:
            rows.setdefault(team, {})[cat] = float(v)
    df = pd.DataFrame(rows).T
    pts = {r["team"]: r for r in s["standings"]}
    df["total_pts"] = [pts[t]["total_pts"] for t in df.index]
    df["batting_pts"] = [pts[t]["batting_pts"] for t in df.index]
    df["pitching_pts"] = [pts[t]["pitching_pts"] for t in df.index]
    df["rank"] = [pts[t]["rank"] for t in df.index]
    df.index.name = "team"
    return df


def load_draft_2025() -> pd.DataFrame:
    d = pd.read_csv(ME / "data" / "draft_log" / "draft_2025.csv")
    d["side"] = np.where(d["position"] == "P", "pitching", "batting")
    d["k"] = d["player_name"].map(norm)
    return d


def load_draft_2026_log() -> pd.DataFrame:
    d = pd.DataFrame(json.loads((ME / "data" / "draft_log" / "draft_2026.json").read_text())["picks"])
    d["k"] = d["player_name"].map(norm)
    return d


def load_draft_2026_rosters() -> pd.DataFrame:
    d = pd.read_csv(HERE / "draft_2026_rosters.csv")
    d["k"] = d["player_name"].map(norm)
    return d


def load_final_rosters() -> dict:
    return json.loads((ME / "data" / "rosters" / "rosters_2026.json").read_text())


def load_transactions(year: int = 2026) -> list:
    return json.loads((ME / "data" / "league_history" / f"transactions_{year}.json").read_text())
