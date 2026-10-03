"""
data_layer.py: shared loaders for the 2026 decision-tools audit.

Read-only with respect to the project: it imports move_evaluator modules
(projections, sgp_engine) and reads data/ plus git history, and writes only
under audit/2026/decisions/cache/.

Pieces:
  * transactions: the CBS 2026 log, flattened to one row per player action,
    with add/drop pairs and trades reconstructed.
  * player ids: name -> MLBAM id from Fangraphs actuals and projections.
  * game logs: MLB Stats API per-game lines (cached), so any player's stats
    can be split at any date (YTD before a move, realized after it).
  * projections: (a) the full-season blend the evaluator used by default
    (use_ros=False), built by the project's own projections.py; (b) Steamer
    ROS snapshots pulled from git history, run through projections'
    _true_ros_* functions with the data directory pointed at the snapshot.
  * SGP: the project's denominators, rate baselines and team AB/IP, applied
    vectorised (same formula as sgp_engine.compute_player_sgp).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ME_DIR = HERE.parents[2]                 # move_evaluator/
REPO = ME_DIR.parent
CACHE = HERE / "cache"
CACHE.mkdir(exist_ok=True)
sys.path.insert(0, str(ME_DIR))

DATA = ME_DIR / "data"
YEAR = 2026
SEASON_START = date(2026, 3, 26)
SEASON_END = date(2026, 9, 27)
MY_TEAM = "Trade Winds"

BAT_CATS = ["avg", "hr", "rbi", "r", "sb"]
PIT_CATS = ["era", "whip", "w", "k", "sv"]
ALL_CATS = BAT_CATS + PIT_CATS
INVERSE = {"era", "whip"}

# Git commits holding in-season Steamer ROS snapshots. The 2026-05-31
# commit's Steamer ROS file is byte-identical to 04-27 (never refreshed),
# so it is not listed separately.
ROS_SNAPSHOTS = {
    date(2026, 4, 27): "2ea60b3",
    date(2026, 7, 3): "4509c69",
}
DEPTH_CHART_COMMITS = {
    date(2026, 7, 1): "db7240d",
    date(2026, 7, 3): "4509c69",
}


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------
_SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv)\b")


def key(name) -> str:
    if not isinstance(name, str):
        return ""
    name = re.sub(r"\((batter|pitcher)\)", "", name, flags=re.I)
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = s.lower().replace(".", "").replace("'", "").replace("-", " ")
    s = _SUFFIX.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


def _aliases() -> dict:
    p = DATA / "player_aliases.json"
    out = {}
    if p.exists():
        for k, v in json.load(open(p)).items():
            if not k.startswith("_"):
                out[key(k)] = key(v)
    # Extra CBS spellings seen in the 2026 log
    out.update({key(a): key(b) for a, b in [
        ("Louie Varland", "Louis Varland"), ("Nate Lowe", "Nathaniel Lowe"),
        ("Michael Burrows", "Mike Burrows"), ("Joseph Ortiz", "Joey Ortiz"),
        ("Richard Palacios", "Richie Palacios"),
    ]})
    return out


ALIASES = _aliases()


def ckey(name) -> str:
    k = key(name)
    return ALIASES.get(k, k)


def side_of(pos: str) -> str:
    pos = str(pos or "")
    parts = {p.strip() for p in pos.split(",")}
    return "pitching" if parts & {"P", "SP", "RP"} else "batting"


def season_frac_remaining(d: date) -> float:
    total = (SEASON_END - SEASON_START).days
    return float(min(1.0, max(0.0, (SEASON_END - d).days / total)))


def season_frac_elapsed(d: date) -> float:
    return 1.0 - season_frac_remaining(d)


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------
def load_transactions() -> pd.DataFrame:
    raw = json.load(open(DATA / "league_history" / f"transactions_{YEAR}.json"))
    rows = []
    for i, t in enumerate(raw):
        dt = datetime.fromisoformat(t["date_dt"])
        for p in t["players"]:
            rows.append(dict(
                txn_id=i, dt=dt, date=dt.date(), team=t["team"],
                player=p["player_name"], pos=p.get("position", ""),
                side=side_of(p.get("position", "")),
                action=p["action_type"], bid=p.get("units_bid"),
                key=ckey(p["player_name"]),
            ))
    df = pd.DataFrame(rows).sort_values(["dt", "txn_id"]).reset_index(drop=True)
    return df


def build_moves(tx: pd.DataFrame) -> pd.DataFrame:
    """One row per Add, with the paired Drop or IL placement from the same
    CBS transaction (CBS groups an add with the drop/IL move it required)."""
    out = []
    for tid, g in tx.groupby("txn_id"):
        adds = g[g.action == "Add"]
        if adds.empty:
            continue
        drops = g[g.action == "Drop"]
        ils = g[g.action == "IL"]
        for _, a in adds.iterrows():
            d = drops.iloc[0] if len(drops) else None
            il = ils.iloc[0] if len(ils) else None
            out.append(dict(
                txn_id=tid, date=a.date, team=a.team,
                player_in=a.player, in_key=a.key, in_side=a.side, in_pos=a.pos,
                bid=a.bid if a.bid is not None and not pd.isna(a.bid) else 0,
                player_out=d.player if d is not None else None,
                out_key=d.key if d is not None else None,
                out_side=d.side if d is not None else None,
                il_player=il.player if il is not None else None,
                kind=("swap" if d is not None else ("il_cover" if il is not None else "add_only")),
            ))
    return pd.DataFrame(out).sort_values(["date", "txn_id"]).reset_index(drop=True)


def build_trades(tx: pd.DataFrame) -> list[dict]:
    """Pair Trade rows into two-sided deals. Each team's Trade rows list the
    players it RECEIVED (verified against the Aug 5 deadline brief). Rows on
    the same day (or one day apart) from exactly two teams form one deal."""
    tr = tx[tx.action == "Trade"].copy().sort_values("dt")
    deals = []
    for d, g in tr.groupby("date"):
        teams = list(dict.fromkeys(g.team))
        while teams:
            a = teams.pop(0)
            b = teams.pop(0) if teams else None
            ga = g[g.team == a]
            gb = g[g.team == b] if b else g.iloc[0:0]
            deals.append(dict(date=d, team_a=a, recv_a=list(ga.player), recv_a_keys=list(ga.key),
                              recv_a_side=list(ga.side), team_b=b, recv_b=list(gb.player),
                              recv_b_keys=list(gb.key), recv_b_side=list(gb.side)))
    return deals


# ---------------------------------------------------------------------------
# Player ids
# ---------------------------------------------------------------------------
def _git_show(commit: str, relpath: str) -> bytes:
    return subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{relpath}"],
                          capture_output=True, check=True).stdout


def build_id_map() -> dict:
    """key -> MLBAM id, from Fangraphs actuals and projections (all on disk)."""
    m: dict[str, int] = {}
    srcs = [
        (DATA / "actuals" / "batting_2026.csv", "Name"),
        (DATA / "actuals" / "pitching_2026.csv", "Name"),
    ]
    for f in ["steamer_ros_batting", "steamer_ros_pitching", "steamer_batting", "steamer_pitching",
              "zips_batting", "zips_pitching", "atc_batting", "atc_pitching"]:
        srcs.append((DATA / "projections" / f"{f}.csv", "PlayerName"))
    for path, col in srcs:
        if not path.exists():
            continue
        df = pd.read_csv(path, usecols=lambda c: c in (col, "xMLBAMID"))
        df = df.dropna(subset=["xMLBAMID"])
        for n, i in zip(df[col], df["xMLBAMID"]):
            k = key(n)
            if k and k not in m:
                try:
                    m[k] = int(i)
                except (TypeError, ValueError):
                    pass
    return m


def _http_json(url: str, tries: int = 3):
    for t in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                return json.loads(r.read())
        except Exception:
            time.sleep(1 + t)
    return None


def resolve_missing_ids(keys_names: dict, id_map: dict) -> dict:
    """MLB people-search fallback for names not in Fangraphs files."""
    cache_p = CACHE / "id_fallback.json"
    cache = json.load(open(cache_p)) if cache_p.exists() else {}
    for k, name in keys_names.items():
        if k in id_map:
            continue
        if k in cache:
            if cache[k]:
                id_map[k] = cache[k]
            continue
        q = urllib.request.quote(re.sub(r"\((Batter|Pitcher)\)", "", name).strip())
        js = _http_json(f"https://statsapi.mlb.com/api/v1/people/search?names={q}&sportIds=1,11,12,13,14")
        pid = None
        if js and js.get("people"):
            pid = js["people"][0]["id"]
        cache[k] = pid
        if pid:
            id_map[k] = pid
    json.dump(cache, open(cache_p, "w"), indent=0)
    return id_map


# ---------------------------------------------------------------------------
# Game logs
# ---------------------------------------------------------------------------
GL_DIR = CACHE / "gamelogs"
GL_DIR.mkdir(exist_ok=True)


def _ip_to_outs(ip) -> int:
    s = str(ip)
    if "." in s:
        a, b = s.split(".")
        return int(a) * 3 + int(b or 0)
    return int(float(s)) * 3


def fetch_gamelog(pid: int, group: str, refresh: bool = False) -> pd.DataFrame:
    p = GL_DIR / f"{group}_{pid}.json"
    if p.exists() and not refresh:
        rows = json.load(open(p))
    else:
        js = _http_json(f"https://statsapi.mlb.com/api/v1/people/{pid}/stats?stats=gameLog&season={YEAR}&group={group}&sportId=1")
        rows = []
        if js:
            for s in (js.get("stats") or [{}])[0].get("splits", []):
                st = s["stat"]
                if group == "hitting":
                    rows.append(dict(date=s["date"], ab=st.get("atBats", 0), h=st.get("hits", 0),
                                     hr=st.get("homeRuns", 0), r=st.get("runs", 0), rbi=st.get("rbi", 0),
                                     sb=st.get("stolenBases", 0), pa=st.get("plateAppearances", 0)))
                else:
                    rows.append(dict(date=s["date"], outs=_ip_to_outs(st.get("inningsPitched", "0.0")),
                                     w=st.get("wins", 0), k=st.get("strikeOuts", 0), sv=st.get("saves", 0),
                                     er=st.get("earnedRuns", 0), h=st.get("hits", 0), bb=st.get("baseOnBalls", 0),
                                     gs=st.get("gamesStarted", 0), gf=st.get("gamesFinished", 0),
                                     team=(s.get("team") or {}).get("id")))
        json.dump(rows, open(p, "w"))
    df = pd.DataFrame(rows)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"]).dt.date
    return df


def fetch_many(pairs: list[tuple[int, str]], workers: int = 12) -> dict:
    out = {}
    with ThreadPoolExecutor(workers) as ex:
        futs = {pr: ex.submit(fetch_gamelog, pr[0], pr[1]) for pr in pairs}
        for pr, f in futs.items():
            out[pr] = f.result()
    return out


def window_line(gl: pd.DataFrame, side: str, start: date | None, end: date | None) -> dict:
    """Sum a game log over [start, end) into a stat line SGP can score."""
    if gl is None or gl.empty:
        return _empty_line(side)
    g = gl
    if start is not None:
        g = g[g.date >= start]
    if end is not None:
        g = g[g.date < end]
    if side == "batting":
        ab, h = g.ab.sum(), g.h.sum()
        return dict(ab=float(ab), pa=float(g.pa.sum()), h=float(h), hr=float(g.hr.sum()), r=float(g.r.sum()),
                    rbi=float(g.rbi.sum()), sb=float(g.sb.sum()), avg=(h / ab if ab else np.nan))
    ip = g.outs.sum() / 3.0
    er, hh, bb = g.er.sum(), g.h.sum(), g.bb.sum()
    return dict(ip=float(ip), w=float(g.w.sum()), k=float(g.k.sum()), sv=float(g.sv.sum()), er=float(er),
                h=float(hh), bb=float(bb), era=(9 * er / ip if ip else np.nan),
                whip=((hh + bb) / ip if ip else np.nan))


def _empty_line(side):
    if side == "batting":
        return dict(ab=0.0, pa=0.0, h=0.0, hr=0.0, r=0.0, rbi=0.0, sb=0.0, avg=np.nan)
    return dict(ip=0.0, w=0.0, k=0.0, sv=0.0, er=0.0, h=0.0, bb=0.0, era=np.nan, whip=np.nan)


def scale_line(line: dict, f: float) -> dict:
    out = dict(line)
    for c in ("ab", "pa", "h", "hr", "r", "rbi", "sb", "ip", "w", "k", "sv", "er", "bb"):
        if c in out and out[c] is not None and not pd.isna(out[c]):
            out[c] = out[c] * f
    return out


# ---------------------------------------------------------------------------
# SGP (project formula, vectorisable)
# ---------------------------------------------------------------------------
class SGP:
    def __init__(self):
        import sgp_engine as se
        self.den = se.load_or_compute_denominators()
        self.base = {c: se.get_rate_baseline(c) for c in ("avg", "era", "whip")}
        self.team_ab, self.team_ip = se._get_team_totals()

    def cats(self, line: dict, side: str) -> dict:
        d = self.den
        out = {}
        if side == "batting":
            ab = float(line.get("ab") or 0)
            if not ab and line.get("pa"):
                ab = 0.9 * float(line["pa"])
            avg = line.get("avg")
            out["avg"] = 0.0 if (not ab or avg is None or pd.isna(avg)) else \
                (float(avg) - self.base["avg"]) * ab / self.team_ab / d["avg"]
            for c in ("hr", "rbi", "r", "sb"):
                v = line.get(c)
                out[c] = 0.0 if v is None or pd.isna(v) else float(v) / d[c]
        else:
            ip = float(line.get("ip") or 0)
            for c in ("era", "whip"):
                v = line.get(c)
                out[c] = 0.0 if (not ip or v is None or pd.isna(v)) else \
                    (self.base[c] - float(v)) * ip / self.team_ip / d[c]
            for c in ("w", "k", "sv"):
                v = line.get(c)
                out[c] = 0.0 if v is None or pd.isna(v) else float(v) / d[c]
        return out

    def total(self, line: dict, side: str) -> float:
        return float(sum(self.cats(line, side).values()))


# ---------------------------------------------------------------------------
# Projections
# ---------------------------------------------------------------------------
def _frame_to_lines(df: pd.DataFrame, side: str) -> dict:
    """key -> stat line dict from a projections.py frame."""
    name_col = "player_name" if "player_name" in df.columns else ("PlayerName" if "PlayerName" in df.columns else "Name")
    cols = ["ab", "pa", "h", "hr", "r", "rbi", "sb", "avg"] if side == "batting" else \
        ["ip", "w", "k", "sv", "era", "whip", "er", "h", "bb", "gs", "g"]
    out = {}
    for _, r in df.iterrows():
        k = key(r[name_col])
        if not k or k in out:
            continue
        out[k] = {c: (float(r[c]) if c in df.columns and pd.notna(r[c]) else np.nan) for c in cols}
    return out


def preseason_blend() -> dict:
    """The full-season blend evaluate_move(use_ros=False) used all season.
    The full-season ATC/Steamer/ZiPS/DC files were never updated in-season
    (identical from the 03-30 commit to the Oct 2 baseline), so this is the
    exact projection set behind every default-mode verdict in 2026."""
    p = CACHE / "preseason_blend.json"
    if p.exists():
        return json.load(open(p))
    import warnings
    warnings.filterwarnings("ignore")
    import projections as pj
    bat = pj.get_blended_batting()
    pit = pj.get_blended_pitching()
    out = {"batting": _frame_to_lines(bat, "batting"), "pitching": _frame_to_lines(pit, "pitching")}
    json.dump(out, open(p, "w"))
    return out


def ros_snapshot(snap_date: date) -> dict:
    """Steamer-ROS-based true ROS lines as the tool computed them on snap_date
    (projections._true_ros_* with data_fetcher.PROJ_DIR pointed at the git
    snapshot; the network auto-refresh is disabled)."""
    p = CACHE / f"ros_{snap_date.isoformat()}.json"
    if p.exists():
        return json.load(open(p))
    commit = ROS_SNAPSHOTS[snap_date]
    d = CACHE / "snapshots" / snap_date.isoformat()
    d.mkdir(parents=True, exist_ok=True)
    for f in ["steamer_ros_batting", "steamer_ros_pitching", "zipsdc_ros_batting", "zipsdc_ros_pitching",
              "depthcharts_ros_batting", "depthcharts_ros_pitching"]:
        (d / f"{f}.csv").write_bytes(_git_show(commit, f"move_evaluator/data/projections/{f}.csv"))
    import warnings
    warnings.filterwarnings("ignore")
    import data_fetcher
    import projections as pj
    old = data_fetcher.PROJ_DIR
    old_refresh = pj._refresh_steamer_ros_if_stale
    try:
        data_fetcher.PROJ_DIR = d
        pj._refresh_steamer_ros_if_stale = lambda *a, **k: None
        bat = pj._true_ros_batting()
        pit = pj._true_ros_pitching()
    finally:
        data_fetcher.PROJ_DIR = old
        pj._refresh_steamer_ros_if_stale = old_refresh
    out = {"batting": _frame_to_lines(bat, "batting"), "pitching": _frame_to_lines(pit, "pitching")}
    json.dump(out, open(p, "w"))
    return out


def ros_estimate(k: str, side: str, d: date, pre: dict, ros: dict) -> tuple[dict | None, str]:
    """Best ROS projection the tool had on date d, scaled to the remaining
    season from d. Uses the latest Steamer ROS snapshot on or before d,
    else the preseason blend scaled by the remaining fraction."""
    snaps = [s for s in sorted(ROS_SNAPSHOTS) if s <= d]
    if snaps:
        s = snaps[-1]
        line = ros[s][side].get(k)
        if line is not None:
            fr_s = season_frac_remaining(s)
            f = season_frac_remaining(d) / fr_s if fr_s > 0 else 0
            return scale_line(line, f), f"steamer_ros_{s.isoformat()}"
    line = pre[side].get(k)
    if line is None:
        return None, "none"
    return scale_line(line, season_frac_remaining(d)), "preseason_scaled"


def load_final_standings() -> dict:
    """team -> {cat: final value} from CBS final standings."""
    st = json.load(open(DATA / "league_history" / f"standings_{YEAR}.json"))
    cmap = {"BA": "avg", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb", "ERA": "era", "WHIP": "whip",
            "W": "w", "K": "k", "S": "sv", "SV": "sv"}
    out: dict[str, dict] = {}
    for c, rows in st["categories"].items():
        cc = cmap.get(c)
        if not cc:
            continue
        for row in rows:
            team, val = row[0], row[1]
            out.setdefault(team, {})[cc] = float(val)
    return out


def roto_points(cats_by_team: dict) -> dict:
    """Tie-split roto points (12 -> 1) per team per category."""
    teams = list(cats_by_team)
    pts = {t: {} for t in teams}
    for c in ALL_CATS:
        vals = {t: cats_by_team[t].get(c) for t in teams if cats_by_team[t].get(c) is not None}
        for t, v in vals.items():
            others = [o for o in vals.values()]
            if c in INVERSE:
                better = sum(1 for o in others if o < v - 1e-12)
                ties = sum(1 for o in others if abs(o - v) <= 1e-12)
            else:
                better = sum(1 for o in others if o > v + 1e-12)
                ties = sum(1 for o in others if abs(o - v) <= 1e-12)
            n = len(vals)
            # ranks better+1 .. better+ties share points
            pts[t][c] = np.mean([n - (better + i) for i in range(ties)])
    return pts


def load_forecast_snapshots() -> dict:
    """date -> {team: {cat: projected final}} from saved weekly forecasts."""
    out = {}
    for f in sorted((DATA / "forecast_snapshots").glob("forecast_2026_*.json")):
        js = json.load(open(f))
        d = datetime.fromisoformat(js["captured_at"]).date()
        out[d] = {r["team"]: dict(r["cats"]) for r in js["projected_standings"]}
    return out
