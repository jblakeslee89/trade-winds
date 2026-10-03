"""Shared loaders for the 2026 forecast audit (read-only use of the repo)."""
from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

AUDIT_DIR = Path(__file__).resolve().parent
ME_DIR = AUDIT_DIR.parents[2]            # move_evaluator/
REPO = ME_DIR.parent
SNAP_DIR = ME_DIR / "data" / "forecast_snapshots"
TABLE_DIR = AUDIT_DIR / "tables"
TABLE_DIR.mkdir(exist_ok=True)
PY = "/opt/anaconda3/bin/python3"

CATS = ["hr", "rbi", "r", "sb", "avg", "w", "k", "sv", "era", "whip"]
COUNT_CATS = ["hr", "rbi", "r", "sb", "w", "k", "sv"]
INVERSE = {"era", "whip"}
CBS_TO_INT = {"BA": "avg", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
              "ERA": "era", "WHIP": "whip", "W": "w", "K": "k", "S": "sv"}

SEASON_START = date(2026, 3, 26)   # same calendar the forecast code uses
SEASON_END = date(2026, 9, 27)


def elapsed_fraction(d: date) -> float:
    tot = (SEASON_END - SEASON_START).days
    return min(max((d - SEASON_START).days / tot, 0.0), 1.0)


def git_show(commit: str, path: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{path}"],
                          capture_output=True, text=True, check=True).stdout


def parse_standings_doc(doc: dict) -> tuple[dict, dict | None]:
    """Return ({team: points}, {team: {cat: value}} or None). Handles both the
    early schema (standings/by_team only) and the later one with categories."""
    pts = {r["team"]: float(r["total_pts"]) for r in doc.get("standings", [])}
    cats = None
    if doc.get("categories"):
        cats = {}
        for k, rows in doc["categories"].items():
            c = CBS_TO_INT.get(k)
            if c is None:
                continue
            for t, v in rows:
                cats.setdefault(t, {})[c] = float(v)
    return pts, cats


def load_final() -> tuple[dict, pd.DataFrame]:
    doc = json.loads((ME_DIR / "data/league_history/standings_2026.json").read_text())
    pts, cats = parse_standings_doc(doc)
    return pts, pd.DataFrame(cats).T[CATS]


def roto_points(cat_df: pd.DataFrame) -> pd.Series:
    """Roto points (12..1, ties averaged) from a team x category frame."""
    tot = pd.Series(0.0, index=cat_df.index)
    for c in CATS:
        v = cat_df[c].astype(float)
        tot += v.rank(method="average", ascending=(c not in INVERSE))
    return tot


def load_snapshots() -> list[dict]:
    out = []
    for f in sorted(SNAP_DIR.glob("forecast_2026_*.json")):
        d = json.loads(f.read_text())
        d["_file"] = f.name
        d["_date"] = date.fromisoformat(d["captured_at"][:10])
        proj = {p["team"]: p for p in d["projected_standings"]}
        d["_proj_pts"] = {t: float(p["proj_points"]) for t, p in proj.items()}
        d["_proj_cats"] = pd.DataFrame({t: p["cats"] for t, p in proj.items()}).T[CATS]
        d["_live_pts"] = {t: float(v["points"]) for t, v in (d.get("actual_standings") or {}).items()}
        out.append(d)
    # Flag same-day duplicates: keep the last run of each calendar day.
    last = {}
    for d in out:
        last[d["_date"]] = d["_file"]
    for d in out:
        d["_primary"] = last[d["_date"]] == d["_file"]
    return out


def corrupt_teams(cats: pd.DataFrame) -> list[str]:
    bad = []
    for t, r in cats.iterrows():
        if r["avg"] <= 0.05 or r["era"] >= 9.0 or r["whip"] >= 1.9:
            bad.append(t)
    return bad


def spearman(a: pd.Series, b: pd.Series) -> float:
    a, b = a.align(b, join="inner")
    return float(a.rank().corr(b.rank()))


def md_table(df: pd.DataFrame, floatfmt: str = "{:.2f}") -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(str(c) for c in cols) + " |",
             "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            if isinstance(v, (float, np.floating)):
                cells.append("" if np.isnan(v) else floatfmt.format(v))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)
