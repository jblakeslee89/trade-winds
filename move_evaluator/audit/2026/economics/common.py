"""
Shared loaders for the 2026 economics audit.

Read-only with respect to the main codebase: existing modules are imported
only for their pure helper functions (position tiers, week of season,
feature builders). Nothing here writes outside audit/2026/economics/.
"""
from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

AUDIT_DIR = Path(__file__).resolve().parent
ME_DIR = AUDIT_DIR.parents[2]            # move_evaluator/
DATA_DIR = ME_DIR / "data"
HIST_DIR = DATA_DIR / "league_history"
INPUT_DIR = AUDIT_DIR / "inputs"
CACHE_DIR = AUDIT_DIR / "cache"
TABLE_DIR = AUDIT_DIR / "tables"
for _d in (CACHE_DIR, TABLE_DIR, CACHE_DIR / "gamelogs"):
    _d.mkdir(parents=True, exist_ok=True)

if str(ME_DIR) not in sys.path:
    sys.path.insert(0, str(ME_DIR))

from bid_history import _position_tier, week_of_season, _units_remaining_at_date  # noqa: E402

SEASON_END = {2026: date(2026, 9, 28)}
# Production models were trained 2026-07-01 22:03 PDT (meta: 2026-07-02T05:03Z).
MODEL_CUTOFF = datetime(2026, 7, 2, 0, 0)

# SGP constants mirror sgp_engine / league_config (fallback rate baselines).
SGP_DENOMS = json.load(open(HIST_DIR / "sgp_denominators.json"))["denominators"]
LEAGUE_BA, LEAGUE_ERA, LEAGUE_WHIP = 0.251, 3.90, 1.225
TEAM_AB, TEAM_IP = 5500, 1440


# ---------------------------------------------------------------------------
# Names and dates
# ---------------------------------------------------------------------------

def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    s = s.lower().replace(".", "").replace("'", "")
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def parse_dt(s):
    if isinstance(s, datetime):
        return s
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def parse_eff(s, fallback: datetime | None):
    try:
        m, d, y = str(s).split("/")
        return date(2000 + int(y), int(m), int(d))
    except Exception:
        return fallback.date() if fallback else None


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------

def load_txns(year: int) -> list[dict]:
    with open(HIST_DIR / f"transactions_{year}.json") as f:
        data = json.load(f)
    for t in data:
        t.setdefault("year", year)
    return data


def build_adds(years) -> pd.DataFrame:
    """One row per Add (including $0 adds), with bid-model features."""
    rows = []
    for y in years:
        txns = load_txns(y)
        for t in txns:
            dt = parse_dt(t.get("date_dt"))
            if dt is None:
                continue
            drops = [(q.get("player_name", ""), q.get("position", "")) for q in t["players"]
                     if q.get("action_type") == "Drop"]
            n_adds = sum(q.get("action_type") == "Add" for q in t["players"])
            for p in t["players"]:
                if p.get("action_type") != "Add":
                    continue
                bid = int(p.get("units_bid") or 0)
                paired = drops[0] if (drops and n_adds == 1) else ("", "")
                rows.append({
                    "year": y, "dt": dt, "eff": parse_eff(t.get("effective_str"), dt),
                    "team": t["team"], "player_name": p.get("player_name", ""),
                    "norm": norm_name(p.get("player_name", "")),
                    "position": p.get("position", ""), "mlb_team": p.get("mlb_team", ""),
                    "units_bid": bid, "month": dt.month,
                    "week": week_of_season(dt.month, dt.day, year=y),
                    "position_tier": _position_tier(p.get("position", "")),
                    "is_closer": 0,
                    "is_pitcher": int(str(p.get("position", "")).upper() in ("P", "SP", "RP")),
                    "units_remaining": _units_remaining_at_date(t["team"], dt, txns, year=y),
                    "cost": t.get("cost", 0.0),
                    "dropped_name": paired[0], "dropped_pos": paired[1],
                })
    df = pd.DataFrame(rows).sort_values("dt").reset_index(drop=True)
    return df


# ---------------------------------------------------------------------------
# NFBC ADP (contemporaneous snapshot) and NFBC AWB market prices
# ---------------------------------------------------------------------------

def _adp_snapshots():
    snaps = []
    for f in sorted((INPUT_DIR / "nfbc_adp").glob("nfbc_adp_*.csv")):
        d = date.fromisoformat(f.stem.replace("nfbc_adp_", ""))
        df = pd.read_csv(f)
        snaps.append((d, dict(zip(df["player"].map(norm_name), df["adp"]))))
    return snaps


def attach_adp(df: pd.DataFrame) -> pd.DataFrame:
    """ADP from the newest snapshot dated on/before the add (no look-ahead).
    Only 2026 snapshots exist, so 2021-2025 rows get NaN (as in production)."""
    snaps = _adp_snapshots()
    out = []
    for _, r in df.iterrows():
        val = np.nan
        if r["year"] == 2026:
            prior = [s for s in snaps if s[0] <= r["dt"].date()]
            if not prior and snaps:
                prior = [snaps[0]]     # preseason adds: earliest (Mar 23) snapshot
            if prior:
                val = prior[-1][1].get(r["norm"], np.nan)
        out.append(val)
    df = df.copy()
    df["nfbc_adp"] = out
    df["nfbc_ownership"] = np.nan
    return df


def load_awb() -> pd.DataFrame:
    rows = []
    for f in sorted((DATA_DIR / "faab_market").glob("nfbc_awb_*.json")):
        d = date.fromisoformat(f.stem.replace("nfbc_awb_", ""))
        for rec in json.load(open(f)):
            rows.append({"scrape_date": d, "norm": norm_name(rec["player_name"]),
                         "awb_week": rec.get("week"), "ayrl_eq": rec.get("ayrl_equivalent")})
    return pd.DataFrame(rows)


def attach_awb(df: pd.DataFrame) -> pd.DataFrame:
    """NFBC AWB price for the same player, scraped no later than 2 days after
    the AYRL add and within 2 NFBC weeks of it."""
    awb = load_awb()
    vals = []
    for _, r in df.iterrows():
        v = np.nan
        if r["year"] == 2026 and not awb.empty:
            c = awb[(awb["norm"] == r["norm"])
                    & (awb["scrape_date"] <= r["dt"].date() + timedelta(days=2))
                    & ((awb["awb_week"] - r["week"]).abs() <= 2)]
            if not c.empty:
                v = float(c.sort_values("scrape_date").iloc[-1]["ayrl_eq"])
        vals.append(v)
    df = df.copy()
    df["awb_ayrl_eq"] = vals
    return df


# ---------------------------------------------------------------------------
# MLB game logs (cached under cache/; fetched once from statsapi.mlb.com)
# ---------------------------------------------------------------------------

def _get_json(url: str):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.load(r)
        except Exception:
            time.sleep(1 + attempt)
    return None


def mlbam_ids(names: list[str]) -> dict[str, int]:
    path = CACHE_DIR / "mlbam_ids.json"
    ids = json.load(open(path)) if path.exists() else {}
    for f in ("batting_2026.csv", "pitching_2026.csv"):
        p = DATA_DIR / "actuals" / f
        if p.exists():
            a = pd.read_csv(p, usecols=["Name", "xMLBAMID"])
            for n, i in zip(a["Name"], a["xMLBAMID"]):
                if pd.notna(i):
                    ids.setdefault(norm_name(n), int(i))
    # CBS spellings that the MLB people search does not resolve.
    alias = {"hao yu lee": 701678, "joseph ortiz": 687401, "louie varland": 686973,
             "michael burrows": 681347, "mike soroka": 647336, "nate lowe": 663993,
             "richard palacios": 680700}
    for k, v in alias.items():
        if ids.get(k, -1) < 0:
            ids[k] = v
    for n in names:
        k = norm_name(n)
        if k in ids:
            continue
        q = urllib.parse.quote(n)
        js = _get_json(f"https://statsapi.mlb.com/api/v1/people/search?names={q}&sportIds=1")
        ppl = (js or {}).get("people", [])
        ids[k] = int(ppl[0]["id"]) if ppl else -1
    json.dump(ids, open(path, "w"), indent=0)
    return ids


def gamelog(pid: int, group: str, season: int = 2026) -> list[dict]:
    path = CACHE_DIR / "gamelogs" / f"{pid}_{group}_{season}.json"
    if path.exists():
        return json.load(open(path))
    js = _get_json(f"https://statsapi.mlb.com/api/v1/people/{pid}/stats?stats=gameLog"
                   f"&season={season}&group={group}")
    games = []
    for blk in (js or {}).get("stats", []):
        for s in blk.get("splits", []):
            games.append({"date": s.get("date"), **s.get("stat", {})})
    json.dump(games, open(path, "w"))
    return games


def _ip_to_float(ip) -> float:
    try:
        whole, _, frac = str(ip).partition(".")
        return int(whole) + (int(frac or 0) / 3.0)
    except Exception:
        return 0.0


def sum_window(games: list[dict], start: date, end: date, group: str) -> dict:
    """Sum counting stats for games with start <= date < end."""
    g = [x for x in games if x.get("date") and start <= date.fromisoformat(x["date"]) < end]
    if group == "hitting":
        keys = {"atBats": "ab", "hits": "h", "homeRuns": "hr", "rbi": "rbi",
                "runs": "r", "stolenBases": "sb", "plateAppearances": "pa"}
        out = {v: float(sum(x.get(k, 0) or 0 for x in g)) for k, v in keys.items()}
    else:
        out = {
            "ip": sum(_ip_to_float(x.get("inningsPitched", 0)) for x in g),
            "er": float(sum(x.get("earnedRuns", 0) or 0 for x in g)),
            "ha": float(sum(x.get("hits", 0) or 0 for x in g)),
            "bb": float(sum(x.get("baseOnBalls", 0) or 0 for x in g)),
            "w": float(sum(x.get("wins", 0) or 0 for x in g)),
            "k": float(sum(x.get("strikeOuts", 0) or 0 for x in g)),
            "sv": float(sum(x.get("saves", 0) or 0 for x in g)),
            "gs": float(sum(x.get("gamesStarted", 0) or 0 for x in g)),
        }
    out["games"] = len(g)
    return out


def sgp_of(stats: dict, group: str) -> dict:
    """Same formula as sgp_engine.compute_player_sgp, applied to realized stats."""
    D = SGP_DENOMS
    if group == "hitting":
        avg = (stats["h"] - LEAGUE_BA * stats["ab"]) / TEAM_AB / D["avg"]
        parts = {"hr": stats["hr"] / D["hr"], "rbi": stats["rbi"] / D["rbi"],
                 "r": stats["r"] / D["r"], "sb": stats["sb"] / D["sb"], "avg": avg}
    else:
        ip = stats["ip"]
        era = (LEAGUE_ERA * ip / 9 - stats["er"]) * 9 / TEAM_IP / D["era"]
        whip = (LEAGUE_WHIP * ip - stats["bb"] - stats["ha"]) / TEAM_IP / D["whip"]
        parts = {"w": stats["w"] / D["w"], "k": stats["k"] / D["k"],
                 "sv": stats["sv"] / D["sv"], "era": era, "whip": whip}
    parts["total"] = sum(parts.values())
    return parts


def tenure_end(add_row, txns: list[dict], season_end: date) -> date:
    """First Drop of the player by the same team, or Trade away, after the add."""
    best = season_end
    for t in txns:
        dt = parse_dt(t.get("date_dt"))
        if dt is None or dt <= add_row["dt"]:
            continue
        for p in t["players"]:
            if norm_name(p.get("player_name", "")) != add_row["norm"]:
                continue
            a = p.get("action_type")
            gone = (a == "Drop" and t["team"] == add_row["team"]) or \
                   (a == "Trade" and p.get("traded_from") == add_row["team"])
            if gone:
                e = parse_eff(t.get("effective_str"), dt)
                if e and e < best:
                    best = e
    return max(best, add_row["eff"])


def write_table(df: pd.DataFrame, name: str, floatfmt: str = ".2f") -> str:
    df.to_csv(TABLE_DIR / f"{name}.csv", index=False)
    md = df.to_markdown(index=False, floatfmt=floatfmt)
    (TABLE_DIR / f"{name}.md").write_text(md + "\n")
    return md
