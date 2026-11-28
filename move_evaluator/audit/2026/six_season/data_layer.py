"""
data_layer.py: loaders for the six-season (2021 to 2026) swap and FAAB backtest.

Extends the approach of audit/2026/decisions/data_layer.py to every season on
disk. Read-only with respect to the project: it imports league_config (season
dates, team AB/IP constants) and reads data/league_history; it never imports
projections.py or calls sgp_engine functions that can refresh or rewrite
files. Everything it writes goes under six_season/cache/.

Pieces
  * transactions: the CBS logs for 2021 to 2026, one row per player action.
  * player directory: MLB Stats API season rosters (id, name, birth date,
    primary position) for 2018 to 2026, so a CBS name can be matched to an
    MLB id in the season the move happened.
  * season totals: one bulk call per season and group, 2018 to 2026 (the
    input to the stand-in projection).
  * game logs: per-game lines for every player who was added or dropped,
    stored as cumulative arrays so any date window is a subtraction.
  * SGP: sgp_engine's formula and the denominators it has on disk, with rate
    baselines measured per season.
"""
from __future__ import annotations

import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ME_DIR = HERE.parents[2]                      # move_evaluator/
DATA = ME_DIR / "data"
HIST = DATA / "league_history"
CACHE = HERE / "cache"
GL_DIR = CACHE / "gamelogs"
TABLES = HERE / "tables"
for _d in (CACHE, GL_DIR, TABLES):
    _d.mkdir(parents=True, exist_ok=True)

if str(ME_DIR) not in sys.path:
    sys.path.insert(0, str(ME_DIR))
import league_config as lc  # noqa: E402  (pure constants and date helpers)

YEARS = list(range(2021, 2027))
STAT_YEARS = list(range(2018, 2027))          # three prior seasons for 2021
API = "https://statsapi.mlb.com/api/v1"

BAT_CATS = ["avg", "hr", "rbi", "r", "sb"]
PIT_CATS = ["era", "whip", "w", "k", "sv"]
ALL_CATS = BAT_CATS + PIT_CATS

BAT_FIELDS = ["pa", "ab", "h", "hr", "r", "rbi", "sb", "g"]
PIT_FIELDS = ["outs", "er", "h", "bb", "k", "w", "sv", "g", "gs"]

# Games in each MLB regular season (2020 was 60); used to put 2020 playing
# time on a full-season footing in the stand-in projection.
SEASON_GAMES = {y: 162 for y in STAT_YEARS}
SEASON_GAMES[2020] = 60


def season_dates(year: int) -> tuple[date, date]:
    return lc.season_dates(year)


def frac_elapsed(year: int, d: date) -> float:
    return float(lc.season_fraction_elapsed(year, d))


def weeks_left(year: int, d: date) -> float:
    return max(0.0, (season_dates(year)[1] - d).days / 7.0)


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------
_SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv)\b")


def key(name) -> str:
    """Same normalisation as the 2026 data layer."""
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
    out.update({key(a): key(b) for a, b in [
        ("Louie Varland", "Louis Varland"), ("Nate Lowe", "Nathaniel Lowe"),
        ("Michael Burrows", "Mike Burrows"), ("Joseph Ortiz", "Joey Ortiz"),
        ("Richard Palacios", "Richie Palacios"),
    ]})
    return out


ALIASES = _aliases()

# CBS spellings that match no MLB roster name, checked by hand against the
# MLB Stats API (id, birth date, club).
ID_BY_NAME = {
    ("josh palacios", "batting"): 641943,       # Joshua Palacios
    ("jake junis", "pitching"): 596001,         # Jakob Junis
    ("jon heasley", "pitching"): 669169,        # Jonathan Heasley
    ("josh h smith", "batting"): 669701,        # Josh Smith, Rangers infielder
    ("logan taylor allen", "pitching"): 671106,  # Logan T. Allen, Cleveland (born 1998)
    ("ji hwan bae", "batting"): 678225,         # Jihwan Bae
    ("mike siani", "batting"): 672279,          # Michael Siani
    ("zach thornton", "pitching"): 804267,      # Zac Thornton, Mets
}
# Two big-leaguers with the same name on the same side of the ball. The
# club CBS prints beside the name (the player's club when the log was
# scraped) says which one was meant.
ID_BY_NAME_YEAR = {
    ("luis garcia", "pitching", 2021): 677651,  # Astros starter (CBS: HOU)
    ("luis garcia", "pitching", 2022): 472610,  # reliever born 1987 (CBS: NYM)
    ("luis garcia", "pitching", 2024): 472610,  # reliever born 1987 (CBS: NYM)
    ("luis garcia", "pitching", 2025): 677651,  # Astros starter (CBS: HOU)
    ("luis castillo", "pitching", 2022): 622491,  # Reds/Mariners starter
    ("luis ortiz", "pitching", 2024): 682847,   # Luis L. Ortiz (CBS: CLE)
    ("luis ortiz", "pitching", 2025): 682847,
    ("max muncy", "batting", 2025): 571970,     # Dodgers (CBS: LAD)
    ("max muncy", "batting", 2026): 691777,     # Athletics (CBS: ATH)
}


def ckey(name) -> str:
    k = key(name)
    return ALIASES.get(k, k)


def side_of(pos: str) -> str:
    parts = {p.strip() for p in str(pos or "").split(",")}
    return "pitching" if parts & {"P", "SP", "RP"} else "batting"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def _http_json(url: str, tries: int = 4):
    for t in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "python-urllib"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception:
            time.sleep(1 + 2 * t)
    return None


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------
def load_transactions() -> pd.DataFrame:
    rows = []
    for y in YEARS:
        raw = json.load(open(HIST / f"transactions_{y}.json"))
        for i, t in enumerate(raw):
            dt = datetime.fromisoformat(t["date_dt"])
            for p in t["players"]:
                rows.append(dict(
                    year=y, txn_id=f"{y}-{i}", dt=dt, date=dt.date(), team=t["team"],
                    player=p["player_name"], pos=p.get("position", ""),
                    side=side_of(p.get("position", "")), action=p["action_type"],
                    bid=p.get("units_bid"), traded_from=p.get("traded_from"),
                    key=ckey(p["player_name"]),
                ))
    return pd.DataFrame(rows).sort_values(["dt", "txn_id"]).reset_index(drop=True)


def build_moves(tx: pd.DataFrame) -> pd.DataFrame:
    """One row per Add. A swap is a CBS transaction holding exactly one Add
    and exactly one Drop; anything else cannot be paired without guessing."""
    out = []
    for tid, g in tx.groupby("txn_id", sort=False):
        adds = g[g.action == "Add"]
        if adds.empty:
            continue
        drops = g[g.action == "Drop"]
        ils = g[g.action == "IL"]
        mins = g[g.action == "Minors"]
        pair = len(adds) == 1 and len(drops) == 1
        for _, a in adds.iterrows():
            d = drops.iloc[0] if pair else None
            if pair:
                kind = "swap"
            elif len(drops):
                kind = "multi"
            elif len(ils):
                kind = "il_cover"
            elif len(mins):
                kind = "minors_cover"
            else:
                kind = "add_only"
            out.append(dict(
                year=a.year, txn_id=tid, date=a.date, team=a.team,
                player_in=a.player, in_key=a.key, in_side=a.side, in_pos=a.pos,
                bid=int(a.bid) if a.bid is not None and not pd.isna(a.bid) else 0,
                player_out=d.player if d is not None else None,
                out_key=d.key if d is not None else None,
                out_side=d.side if d is not None else None,
                out_pos=d.pos if d is not None else None,
                kind=kind,
            ))
    return pd.DataFrame(out).sort_values(["date", "txn_id"]).reset_index(drop=True)


def tenure_end(tx_year: pd.DataFrame, team: str, k: str, start: date, season_end: date) -> date:
    """First date after the add on which the team dropped the player or
    traded him away; season end if neither happened."""
    later = tx_year[(tx_year.key == k) & (tx_year.date > start)]
    gone = later[((later.action == "Drop") & (later.team == team)) |
                 ((later.action == "Trade") & (later.traded_from == team))]
    if gone.empty:
        return season_end + timedelta(days=1)
    return min(gone.date.min(), season_end + timedelta(days=1))


# ---------------------------------------------------------------------------
# Player directory (MLB Stats API season rosters)
# ---------------------------------------------------------------------------
def player_directory(year: int) -> list[dict]:
    p = CACHE / f"players_{year}.json"
    if p.exists():
        return json.load(open(p))
    js = _http_json(f"{API}/sports/1/players?season={year}")
    if not js:
        raise RuntimeError(f"player directory {year} unavailable")
    rows = []
    for x in js["people"]:
        rows.append(dict(
            id=x["id"], name=x.get("fullName", ""),
            alt=[x.get("nameFirstLast", ""), f"{x.get('useName', '')} {x.get('lastName', '')}",
                 f"{x.get('firstName', '')} {x.get('lastName', '')}",
                 f"{x.get('nickName', '') or ''} {x.get('lastName', '')}"],
            birth=x.get("birthDate"), pos=(x.get("primaryPosition") or {}).get("abbreviation", ""),
        ))
    json.dump(rows, open(p, "w"))
    return rows


def _dir_side(pos: str) -> str:
    return "pitching" if pos == "P" else ("both" if pos == "TWP" else "batting")


class Directory:
    """Name lookup across season rosters, nearest season first."""

    def __init__(self):
        self.by_year: dict[int, dict[str, list[dict]]] = {}
        self.birth: dict[int, str] = {}
        self.pos: dict[int, str] = {}
        for y in STAT_YEARS:
            idx: dict[str, list[dict]] = {}
            for r in player_directory(y):
                if r.get("birth"):
                    self.birth[r["id"]] = r["birth"]
                self.pos[r["id"]] = r["pos"]
                for n in {key(r["name"]), *(key(a) for a in r["alt"])}:
                    if n:
                        idx.setdefault(n, [])
                        if all(c["id"] != r["id"] for c in idx[n]):
                            idx[n].append(r)
            self.by_year[y] = idx

    def candidates(self, k: str, side: str, year: int) -> tuple[list[dict], int | None]:
        """Players named k on the right side of the ball, from the roster of
        the move's season if he is on it, else the nearest other season."""
        order = sorted(STAT_YEARS, key=lambda y: (abs(y - year), -y))
        for y in order:
            c = self.by_year[y].get(k, [])
            c = [r for r in c if _dir_side(r["pos"]) in (side, "both")] or \
                ([r for r in c] if len(c) == 1 else [])
            if c:
                return c, y
        return [], None

    def age(self, pid: int, year: int) -> float | None:
        b = self.birth.get(pid)
        if not b:
            return None
        bd = date.fromisoformat(b)
        return (date(year, 7, 1) - bd).days / 365.25


def _search_fallback(names: dict[tuple[str, str], str]) -> dict:
    """MLB people search for names on no 2018 to 2026 roster (players who
    never reached the majors in that span, or CBS spellings)."""
    p = CACHE / "id_fallback.json"
    cache = json.load(open(p)) if p.exists() else {}
    changed = False
    for (k, side), name in names.items():
        ck = f"{k}|{side}"
        if ck in cache:
            continue
        clean = re.sub(r"\((Batter|Pitcher)\)", "", name).strip()
        js = _http_json(f"{API}/people/search?names={urllib.parse.quote(clean)}&sportIds=1,11,12,13,14")
        pid = None
        for x in (js or {}).get("people", []):
            ps = _dir_side((x.get("primaryPosition") or {}).get("abbreviation", ""))
            if ps in (side, "both"):
                pid = x["id"]
                break
        if pid is None and js and js.get("people"):
            pid = js["people"][0]["id"]
        cache[ck] = pid
        changed = True
    if changed:
        json.dump(cache, open(p, "w"), indent=0)
    return cache


# ---------------------------------------------------------------------------
# Season totals (bulk)
# ---------------------------------------------------------------------------
def _ip_to_outs(ip) -> int:
    s = str(ip)
    if "." in s:
        a, b = s.split(".")
        return int(a) * 3 + int(b or 0)
    return int(float(s)) * 3


def season_totals(year: int, group: str) -> dict[int, dict]:
    """pid -> season line, one bulk call (traded players come back combined)."""
    p = CACHE / f"season_{group}_{year}.json"
    if p.exists():
        return {int(k): v for k, v in json.load(open(p)).items()}
    js = _http_json(f"{API}/stats?stats=season&group={group}&season={year}&sportIds=1&playerPool=ALL&limit=5000")
    if not js:
        raise RuntimeError(f"season totals {group} {year} unavailable")
    out = {}
    for s in js["stats"][0]["splits"]:
        st, pid = s["stat"], s["player"]["id"]
        if group == "hitting":
            out[pid] = dict(pa=st.get("plateAppearances", 0), ab=st.get("atBats", 0), h=st.get("hits", 0),
                            hr=st.get("homeRuns", 0), r=st.get("runs", 0), rbi=st.get("rbi", 0),
                            sb=st.get("stolenBases", 0), g=st.get("gamesPlayed", 0),
                            pos=(s.get("position") or {}).get("abbreviation", ""))
        else:
            out[pid] = dict(outs=_ip_to_outs(st.get("inningsPitched", "0.0")), er=st.get("earnedRuns", 0),
                            h=st.get("hits", 0), bb=st.get("baseOnBalls", 0), k=st.get("strikeOuts", 0),
                            w=st.get("wins", 0), sv=st.get("saves", 0), g=st.get("gamesPitched", st.get("gamesPlayed", 0)),
                            gs=st.get("gamesStarted", 0))
    json.dump(out, open(p, "w"))
    return out


# ---------------------------------------------------------------------------
# Game logs
# ---------------------------------------------------------------------------
def fetch_gamelog(pid: int, group: str, year: int) -> list[dict] | None:
    """Per-game rows for one player-season. None means the fetch failed
    (nothing is cached, so a rerun tries again); [] means no MLB games."""
    p = GL_DIR / f"{group}_{pid}_{year}.json"
    if p.exists():
        return json.load(open(p))
    js = _http_json(f"{API}/people/{pid}/stats?stats=gameLog&season={year}&group={group}&sportId=1")
    if js is None:
        return None
    rows = []
    for s in (js.get("stats") or [{}])[0].get("splits", []):
        st = s["stat"]
        if group == "hitting":
            rows.append(dict(date=s["date"], pa=st.get("plateAppearances", 0), ab=st.get("atBats", 0),
                             h=st.get("hits", 0), hr=st.get("homeRuns", 0), r=st.get("runs", 0),
                             rbi=st.get("rbi", 0), sb=st.get("stolenBases", 0), g=1))
        else:
            rows.append(dict(date=s["date"], outs=_ip_to_outs(st.get("inningsPitched", "0.0")),
                             er=st.get("earnedRuns", 0), h=st.get("hits", 0), bb=st.get("baseOnBalls", 0),
                             k=st.get("strikeOuts", 0), w=st.get("wins", 0), sv=st.get("saves", 0),
                             g=1, gs=st.get("gamesStarted", 0)))
    json.dump(rows, open(p, "w"))
    return rows


class GameLog:
    """Cumulative arrays for one player-season; window sums by subtraction."""
    __slots__ = ("ords", "cum", "fields")

    def __init__(self, rows: list[dict], group: str):
        self.fields = BAT_FIELDS if group == "hitting" else PIT_FIELDS
        rows = sorted(rows, key=lambda r: r["date"])
        self.ords = np.array([date.fromisoformat(r["date"]).toordinal() for r in rows], dtype=np.int64)
        m = np.array([[float(r.get(f, 0) or 0) for f in self.fields] for r in rows], dtype=float).reshape(len(rows), len(self.fields))
        self.cum = np.vstack([np.zeros((1, len(self.fields))), np.cumsum(m, axis=0)])

    def window(self, start: date | None, end: date | None) -> dict:
        """Sum of games with start <= game date < end."""
        i0 = 0 if start is None else int(np.searchsorted(self.ords, start.toordinal(), side="left"))
        i1 = len(self.ords) if end is None else int(np.searchsorted(self.ords, end.toordinal(), side="left"))
        v = self.cum[max(i1, i0)] - self.cum[i0]
        return dict(zip(self.fields, v.tolist()))


def fetch_logs(triples: list[tuple[int, str, int]], workers: int = 12) -> tuple[dict, list]:
    """(pid, group, year) -> GameLog, plus the list of fetches that failed."""
    out, failed = {}, []
    with ThreadPoolExecutor(workers) as ex:
        futs = {t: ex.submit(fetch_gamelog, *t) for t in triples}
        for t, f in futs.items():
            rows = f.result()
            if rows is None:
                failed.append(t)
                continue
            out[t] = GameLog(rows, t[1])
    return out, failed


def to_line(w: dict, side: str) -> dict:
    """Window sums -> a stat line in the shape the SGP formula reads."""
    if side == "batting":
        ab, h = w.get("ab", 0.0), w.get("h", 0.0)
        return dict(pa=w.get("pa", 0.0), ab=ab, h=h, hr=w.get("hr", 0.0), r=w.get("r", 0.0),
                    rbi=w.get("rbi", 0.0), sb=w.get("sb", 0.0), g=w.get("g", 0.0),
                    avg=(h / ab if ab else np.nan))
    ip = w.get("outs", 0.0) / 3.0
    er, hh, bb = w.get("er", 0.0), w.get("h", 0.0), w.get("bb", 0.0)
    return dict(ip=ip, er=er, h=hh, bb=bb, k=w.get("k", 0.0), w=w.get("w", 0.0), sv=w.get("sv", 0.0),
                g=w.get("g", 0.0), gs=w.get("gs", 0.0),
                era=(9 * er / ip if ip else np.nan), whip=((hh + bb) / ip if ip else np.nan))


EMPTY = {"batting": to_line({}, "batting"), "pitching": to_line({}, "pitching")}

_BAT_COUNT = ("pa", "ab", "h", "hr", "r", "rbi", "sb", "g")
_PIT_COUNT = ("ip", "er", "h", "bb", "k", "w", "sv", "g", "gs")


def scale_line(line: dict, f: float, side: str) -> dict:
    """Counting stats times f; rates unchanged."""
    out = dict(line)
    for c in (_BAT_COUNT if side == "batting" else _PIT_COUNT):
        if c in out:
            out[c] = out[c] * f
    return out


# ---------------------------------------------------------------------------
# SGP
# ---------------------------------------------------------------------------
def engine_denominators() -> dict:
    """The denominators sgp_engine.load_or_compute_denominators() returns,
    read straight from its cache file (calling the function could rewrite
    the file if the cached seasons ever disagree with the standings on disk)."""
    raw = json.load(open(HIST / "sgp_denominators.json"))
    return {k: float(v) for k, v in raw["denominators"].items()}


# sgp_engine's fallback baselines; the live tool derives its own from the
# current projection pool. Used here only for a sensitivity check.
ENGINE_FALLBACK_BASE = {"avg": 0.251, "era": 3.90, "whip": 1.225}

# What the October 3 audit scored with: the denominator file as it stood
# then (git 5c7377d, adjacent-pair method on 2021 to 2025) and, in the
# economics audit, team totals of 5,500 AB and 1,440 IP. Used only to
# reconcile this backtest's 2026 figures with the audit's.
AUDIT_2026_DENOMS = {"avg": 0.0021, "hr": 9.8852, "rbi": 19.1515, "r": 19.6154, "sb": 8.6825,
                     "era": 0.0801, "whip": 0.0182, "w": 3.5167, "k": 42.0909, "sv": 6.1719}
AUDIT_2026_ECON_TEAM = (5500.0, 1440.0)


def season_baselines(year: int, n_teams: int) -> dict:
    """Rate baselines measured on the season itself: AB-weighted AVG of the
    top (14 x teams) hitters by PA, IP-weighted ERA and WHIP of the top
    (9 x teams) pitchers by IP. Mirrors how sgp_engine builds its baselines
    from the projection pool."""
    bat = pd.DataFrame.from_dict(season_totals(year, "hitting"), orient="index")
    pit = pd.DataFrame.from_dict(season_totals(year, "pitching"), orient="index")
    tb = bat.nlargest(14 * n_teams, "pa")
    tp = pit.nlargest(9 * n_teams, "outs")
    ip = tp.outs.sum() / 3.0
    return {"avg": float(tb.h.sum() / tb.ab.sum()), "era": float(9 * tp.er.sum() / ip),
            "whip": float((tp.h.sum() + tp.bb.sum()) / ip)}


class SGP:
    """sgp_engine.compute_player_sgp, per category, without its rounding."""

    def __init__(self, base: dict, den: dict | None = None, team_ab: float | None = None,
                 team_ip: float | None = None):
        self.den = den or engine_denominators()
        self.base = base
        self.team_ab = team_ab or round(float(lc.TEAM_AB_FULL) / 10.0) * 10.0
        self.team_ip = team_ip or round(float(lc.TEAM_IP_FULL) / 10.0) * 10.0

    def cats(self, line: dict, side: str) -> dict:
        d = self.den
        out = {}
        if side == "batting":
            ab = float(line.get("ab") or 0)
            avg = line.get("avg")
            out["avg"] = 0.0 if (not ab or avg is None or pd.isna(avg)) else \
                (float(avg) - self.base["avg"]) * ab / self.team_ab / d["avg"]
            for c in ("hr", "rbi", "r", "sb"):
                out[c] = float(line.get(c) or 0.0) / d[c]
        else:
            ip = float(line.get("ip") or 0)
            for c in ("era", "whip"):
                v = line.get(c)
                out[c] = 0.0 if (not ip or v is None or pd.isna(v)) else \
                    (self.base[c] - float(v)) * ip / self.team_ip / d[c]
            for c in ("w", "k", "sv"):
                out[c] = float(line.get(c) or 0.0) / d[c]
        return out

    def total(self, line: dict, side: str) -> float:
        return float(sum(self.cats(line, side).values()))


def league_teams(year: int) -> int:
    return int(json.load(open(HIST / f"standings_{year}.json"))["num_teams"])


# ---------------------------------------------------------------------------
# Id resolution for every player in the transaction logs
# ---------------------------------------------------------------------------
def resolve_ids(tx: pd.DataFrame, directory: Directory) -> tuple[dict, pd.DataFrame]:
    """(year, key, side) -> MLB id, plus a report row per player-season.

    Same-name players are separated by side of the ball, then by who was on
    a big-league roster that season, then by playing time that season."""
    need = tx[tx.action.isin(["Add", "Drop"])].drop_duplicates(["year", "key", "side"])
    ids, report, missing = {}, [], {}
    totals = {(y, g): season_totals(y, g) for y in STAT_YEARS for g in ("hitting", "pitching")}
    for r in need.itertuples():
        fixed = ID_BY_NAME_YEAR.get((r.key, r.side, r.year)) or ID_BY_NAME.get((r.key, r.side))
        if fixed:
            ids[(r.year, r.key, r.side)] = fixed
            report.append(dict(year=r.year, player=r.player, side=r.side, mlb_id=fixed,
                               matched_on="hand-checked table", note="spelling or same-name case"))
            continue
        cands, src_year = directory.candidates(r.key, r.side, r.year)
        grp = "hitting" if r.side == "batting" else "pitching"
        vol = "pa" if r.side == "batting" else "outs"
        if not cands:
            missing[(r.key, r.side)] = r.player
            continue
        note = "unique"
        if len(cands) > 1:
            cands = sorted(cands, key=lambda c: -float(totals[(r.year, grp)].get(c["id"], {}).get(vol, 0)))
            note = "same name, took most playing time"
        ids[(r.year, r.key, r.side)] = cands[0]["id"]
        report.append(dict(year=r.year, player=r.player, side=r.side, mlb_id=cands[0]["id"],
                           matched_on=f"roster {src_year}", note=note))
    fb = _search_fallback(missing)
    for r in need.itertuples():
        if (r.key, r.side) not in missing:
            continue
        pid = fb.get(f"{r.key}|{r.side}")
        if pid:
            ids[(r.year, r.key, r.side)] = int(pid)
        report.append(dict(year=r.year, player=r.player, side=r.side, mlb_id=pid,
                           matched_on="people search" if pid else "unmatched",
                           note="not on any 2018 to 2026 big-league roster"))
    return ids, pd.DataFrame(report)
