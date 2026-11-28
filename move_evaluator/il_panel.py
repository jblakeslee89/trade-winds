"""
il_panel.py — Real-outcome IL probability model for the Trade Winds forecast.

Replaces the synthetic-label injury heuristic with probabilities estimated
from actual MLB injured-list outcomes (league IL history, 2021-2026).

Data sources (MLB Stats API, free, no auth; same endpoint family as
data_fetcher.fetch_il_history):
  - /transactions per season, fetched in MONTHLY windows because the API
    caps a single response at 5,000 rows and a full season has more.
    Cached at data/il_history/il_{year}.csv (same schema as data_fetcher).
  - /sports/1/players?season={year}: every player who appeared in MLB that
    season, with MLB id, primary position, and birth date. Cached at
    data/il_history/players_{year}.csv. This is the panel denominator.

Panel definition
----------------
One row per (player, season) for seasons 2023-2025. Population: players on
an MLB roster in season Y who were also in MLB in season Y-1 ("established"
players — the closest available proxy for fantasy-rostered regulars; pure
call-ups are excluded because their IL exposure is not comparable).

Features, all known at the season-Y reference date (opening day):
  - prior1: IL stints beginning in the 365 days before the reference date
  - prior2: IL stints beginning 365-730 days before the reference date
  - pos_group: P (pitchers), C (catchers), B (everyone else)
  - age: (reference date - birth date) in years

Outcomes:
  - event: any IL placement during season Y
  - il_days: total days on IL during season Y (placement-to-activation
    pairs; open stints capped at season end)
  - missed_frac = min(il_days, SEASON_DAYS) / SEASON_DAYS, SEASON_DAYS = 186

Model
-----
Logistic regression for P(any IL event in a full season), validated with
season-grouped (leave-one-season-out) cross-validation; plus stratified
empirical bucket rates (prior1 bucket x position group) as a fallback basis,
and an empirical quantile grid of missed_frac given an event, per position
group, used as the sampling distribution in the Monte Carlo forecast.

The fitted artifact is saved to data/il_history/il_event_model.json and is
pure JSON: inference (injury_model.il_probability) needs numpy only, not
scikit-learn.

Window scaling: a probability fitted on full-season windows is rescaled to
a partial remaining-season window w via the constant-hazard identity
p_w = 1 - (1 - p_season) ** w.

CLI:  python il_panel.py --train   (fetches caches as needed, fits, saves)
"""

from __future__ import annotations

import json
import re
import unicodedata
import warnings
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from league_config import current_year

_ME_DIR  = Path(__file__).parent
IL_DIR   = _ME_DIR / "data" / "il_history"
IL_DIR.mkdir(parents=True, exist_ok=True)

ARTIFACT_PATH = IL_DIR / "il_event_model.json"

_MLB_API_BASE = "https://statsapi.mlb.com/api/v1"

# Regular-season length in days; denominator for missed_frac.
SEASON_DAYS = 186

# Season window used for pairing/capping stints (matches season_forecast).
_SEASON_START_MD = (3, 15)   # reference date: just before opening day
_SEASON_END_MD   = (9, 28)

# Panel / training configuration.
# Seasons with a full two-year feature lookback. 2026 was added in November
# 2026 (the 2026 audit scored the 2023-25 fit on it out of sample: AUC 0.586).
# Add each finished season in the fall, after refreshing its player list:
#   fetch_season_players(year, force=True); train_and_save()
TRAIN_YEARS   = [2023, 2024, 2025, 2026]
FETCH_YEARS   = list(range(2021, current_year() + 1))

# Inference probability clamp (full or partial window).
P_CLAMP_LO = 0.02
P_CLAMP_HI = 0.90

# Feature caps
_STINT_CAP = 3


# ---------------------------------------------------------------------------
# Fetch + cache (MLB Stats API)
# ---------------------------------------------------------------------------

def _season_ref_date(year: int) -> date:
    return date(year, *_SEASON_START_MD)


def _season_end_date(year: int) -> date:
    return date(year, *_SEASON_END_MD)


def fetch_season_transactions(year: int, force: bool = False) -> pd.DataFrame:
    """
    All MLB transactions for a season, cached at data/il_history/il_{year}.csv
    (same schema as data_fetcher.fetch_il_history). Fetched in monthly windows
    because the API caps one response at 5,000 rows; a cache with >= 5,000
    rows is treated as truncated and refetched.
    """
    import requests

    cache = IL_DIR / f"il_{year}.csv"
    if cache.exists() and not force:
        df = pd.read_csv(cache)
        # The legacy single-shot fetch (data_fetcher.fetch_il_history) capped
        # at exactly 5,000 rows; monthly-window fetches land elsewhere.
        if len(df) != 5000:
            return df
        print(f"[il_panel] {cache.name} looks truncated ({len(df)} rows); refetching...")

    print(f"[il_panel] Fetching {year} transactions from MLB Stats API (monthly windows)...")
    rows: list[dict] = []
    today = date.today()
    for month in range(2, 12):       # Feb..Nov covers spring training + postseason moves
        start = date(year, month, 1)
        end   = (date(year, month + 1, 1) - timedelta(days=1)) if month < 11 else date(year, 11, 30)
        if start > today:
            break
        try:
            resp = requests.get(
                f"{_MLB_API_BASE}/transactions",
                params={"sportId": 1, "startDate": start.isoformat(),
                        "endDate": end.isoformat(), "limit": 5000},
                timeout=30,
            )
            resp.raise_for_status()
            txs = resp.json().get("transactions", [])
        except Exception as e:
            warnings.warn(f"[il_panel] {year}-{month:02d} fetch failed: {e}", stacklevel=2)
            continue
        for tx in txs:
            rows.append({
                "player_id":   (tx.get("person") or {}).get("id"),
                "player_name": (tx.get("person") or {}).get("fullName"),
                "date":        tx.get("date", ""),
                "type":        tx.get("typeDesc", "") or (tx.get("type") or {}).get("description", ""),
                "description": tx.get("description", ""),
                "team":        (tx.get("toTeam") or {}).get("abbreviation", ""),
            })

    df = pd.DataFrame(rows).drop_duplicates()
    df["_year"] = year
    if not df.empty:
        df.to_csv(cache, index=False)
        print(f"[il_panel] Saved {len(df)} transactions to {cache}")
    return df


def fetch_season_players(year: int, force: bool = False) -> pd.DataFrame:
    """
    Every player who appeared in MLB in a season (id, name, position, birth
    date), from /sports/1/players. Cached at data/il_history/players_{year}.csv.
    """
    import requests

    cache = IL_DIR / f"players_{year}.csv"
    if cache.exists() and not force:
        return pd.read_csv(cache)

    print(f"[il_panel] Fetching {year} MLB player list...")
    try:
        resp = requests.get(
            f"{_MLB_API_BASE}/sports/1/players",
            params={"season": year}, timeout=30,
        )
        resp.raise_for_status()
        people = resp.json().get("people", [])
    except Exception as e:
        warnings.warn(f"[il_panel] player-list fetch failed for {year}: {e}", stacklevel=2)
        return pd.DataFrame()

    rows = [{
        "player_id":  p.get("id"),
        "player_name": p.get("fullName"),
        "position":   (p.get("primaryPosition") or {}).get("abbreviation", ""),
        "birth_date": p.get("birthDate", ""),
    } for p in people]
    df = pd.DataFrame(rows)
    if not df.empty:
        df.to_csv(cache, index=False)
        print(f"[il_panel] Saved {len(df)} players to {cache}")
    return df


# ---------------------------------------------------------------------------
# IL event extraction
# ---------------------------------------------------------------------------

# "Boston Red Sox placed 1B Romy Gonzalez on the 10-day injured list ..."
_PLACED_RE   = re.compile(r"\bplaced\b.*\binjured list\b|\bplaced\b.*\bdisabled list\b",
                          re.IGNORECASE)
# 10-day -> 60-day transfers are the SAME stint, not a new one.
_TRANSFER_RE = re.compile(r"\btransferred\b", re.IGNORECASE)
_ACTIVATE_RE = re.compile(r"\bactivated\b|\breinstated\b", re.IGNORECASE)


def extract_il_stints(tx: pd.DataFrame, year: int) -> pd.DataFrame:
    """
    Pair IL placements with the next activation per player to build a stint
    table: [player_id, start, end, days, open]. Open stints (no activation in
    the data) are capped at the season end (or the data's last date for an
    in-progress season).
    """
    if tx.empty:
        return pd.DataFrame(columns=["player_id", "start", "end", "days", "open"])

    desc = tx["description"].fillna("")
    placed = tx[desc.str.contains(_PLACED_RE) & ~desc.str.contains(_TRANSFER_RE)].copy()
    acts   = tx[desc.str.contains(_ACTIVATE_RE)].copy()

    placed["date"] = pd.to_datetime(placed["date"], errors="coerce")
    acts["date"]   = pd.to_datetime(acts["date"],   errors="coerce")
    placed = placed.dropna(subset=["date", "player_id"])
    acts   = acts.dropna(subset=["date", "player_id"])

    data_max = pd.to_datetime(tx["date"], errors="coerce").max()
    season_end = pd.Timestamp(_season_end_date(year))
    cap_end = min(season_end, data_max) if pd.notna(data_max) else season_end

    acts_by_pid: dict = {
        pid: sorted(g["date"].tolist()) for pid, g in acts.groupby("player_id")
    }

    rows = []
    for pid, g in placed.groupby("player_id"):
        starts = sorted(g["date"].tolist())
        p_acts = acts_by_pid.get(pid, [])
        for i, s in enumerate(starts):
            nxt_start = starts[i + 1] if i + 1 < len(starts) else None
            end = None
            for a in p_acts:
                if a > s and (nxt_start is None or a <= nxt_start):
                    end = a
                    break
            is_open = end is None
            if is_open:
                end = max(cap_end, s)
            days = max((end - s).days, 1)
            rows.append({"player_id": int(pid), "start": s, "end": end,
                         "days": days, "open": is_open})
    return pd.DataFrame(rows)


def load_all_stints(years=FETCH_YEARS, force: bool = False) -> pd.DataFrame:
    """Concatenated stint table across seasons (fetching caches as needed)."""
    frames = []
    for y in years:
        tx = fetch_season_transactions(y, force=force)
        st = extract_il_stints(tx, y)
        if not st.empty:
            st["_year"] = y
            frames.append(st)
    if not frames:
        return pd.DataFrame(columns=["player_id", "start", "end", "days", "open", "_year"])
    return pd.concat(frames, ignore_index=True)


# ---------------------------------------------------------------------------
# Panel construction
# ---------------------------------------------------------------------------

def _pos_group(position: str) -> str:
    p = str(position or "").strip().upper()
    if p in ("P", "SP", "RP", "CL", "LHP", "RHP", "TWP"):
        return "P"
    if p == "C":
        return "C"
    return "B"


def _age_at(birth_date: str, ref: date) -> float:
    try:
        b = pd.to_datetime(birth_date, errors="coerce")
        if pd.isna(b):
            return np.nan
        return (pd.Timestamp(ref) - b).days / 365.25
    except Exception:
        return np.nan


def _stints_in_window(stints: pd.DataFrame, pid: int,
                      lo: pd.Timestamp, hi: pd.Timestamp) -> tuple[int, int]:
    """(#stints starting in [lo, hi), total days of those stints)."""
    g = stints[(stints["player_id"] == pid)
               & (stints["start"] >= lo) & (stints["start"] < hi)]
    return len(g), int(g["days"].sum()) if len(g) else 0


def build_panel(train_years=TRAIN_YEARS, force: bool = False) -> pd.DataFrame:
    """
    Player-season panel with features known at the season reference date and
    real IL outcomes for that season.
    """
    stints = load_all_stints(force=force)
    if stints.empty:
        return pd.DataFrame()
    stints = stints.sort_values("start")

    frames = []
    for y in train_years:
        players      = fetch_season_players(y)
        players_prev = fetch_season_players(y - 1)
        if players.empty or players_prev.empty:
            continue
        prev_ids = set(players_prev["player_id"].dropna().astype(int))
        pop = players[players["player_id"].astype("Int64").isin(prev_ids)].copy()

        ref  = pd.Timestamp(_season_ref_date(y))
        end  = pd.Timestamp(_season_end_date(y))
        lo1, lo2 = ref - pd.Timedelta(days=365), ref - pd.Timedelta(days=730)

        # Index stints once per year for speed
        sidx = {pid: g for pid, g in stints.groupby("player_id")}

        rows = []
        for _, pr in pop.iterrows():
            pid = int(pr["player_id"])
            g = sidx.get(pid)
            if g is None:
                p1 = p2 = d1 = 0
                season_stints = 0
                il_days = 0
            else:
                w1 = g[(g["start"] >= lo1) & (g["start"] < ref)]
                w2 = g[(g["start"] >= lo2) & (g["start"] < lo1)]
                p1, d1 = len(w1), int(w1["days"].sum())
                p2 = len(w2)
                sw = g[(g["start"] >= ref) & (g["start"] <= end)]
                season_stints = len(sw)
                il_days = int(sw["days"].sum())
            rows.append({
                "player_id":   pid,
                "player_name": pr["player_name"],
                "season":      y,
                "prior1":      p1,
                "prior1_days": d1,
                "prior2":      p2,
                "pos_group":   _pos_group(pr["position"]),
                "age":         _age_at(pr["birth_date"], ref.date()),
                "event":       int(season_stints > 0),
                "il_days":     il_days,
                "missed_frac": min(il_days, SEASON_DAYS) / SEASON_DAYS,
            })
        frames.append(pd.DataFrame(rows))
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


# ---------------------------------------------------------------------------
# Model fit + artifact
# ---------------------------------------------------------------------------

FEATURES = ["prior1_c", "prior2_c", "is_p", "is_c", "age_c"]


def _design(panel: pd.DataFrame) -> np.ndarray:
    age = panel["age"].to_numpy(dtype=float)
    age_c = np.where(np.isfinite(age), (age - 27.0) / 5.0, 0.0)
    return np.column_stack([
        np.minimum(panel["prior1"].to_numpy(dtype=float), _STINT_CAP),
        np.minimum(panel["prior2"].to_numpy(dtype=float), _STINT_CAP),
        (panel["pos_group"] == "P").to_numpy(dtype=float),
        (panel["pos_group"] == "C").to_numpy(dtype=float),
        age_c,
    ])


def fit_model(panel: pd.DataFrame) -> dict:
    """
    Fit the logistic P(any IL event | season) model with season-grouped CV,
    plus bucket rates and missed-fraction quantiles. Returns the artifact dict.
    """
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score

    X = _design(panel)
    y = panel["event"].to_numpy(dtype=int)
    seasons = panel["season"].to_numpy()

    # Season-grouped CV (leave one season out)
    oof = np.full(len(y), np.nan)
    auc_by_year = {}
    for hold in sorted(set(seasons)):
        tr, te = seasons != hold, seasons == hold
        clf = LogisticRegression(C=1.0, max_iter=2000)
        clf.fit(X[tr], y[tr])
        p = clf.predict_proba(X[te])[:, 1]
        oof[te] = p
        auc_by_year[int(hold)] = round(float(roc_auc_score(y[te], p)), 4)

    auc_pooled = round(float(roc_auc_score(y, oof)), 4)

    # Calibration by decile of OOF prediction
    dec = pd.qcut(oof, 10, labels=False, duplicates="drop")
    calib = []
    for d in sorted(pd.unique(dec)):
        m = dec == d
        calib.append({
            "decile":  int(d),
            "n":       int(m.sum()),
            "pred":    round(float(oof[m].mean()), 4),
            "obs":     round(float(y[m].mean()), 4),
        })

    # Final model on all training seasons
    clf = LogisticRegression(C=1.0, max_iter=2000)
    clf.fit(X, y)

    # Stratified empirical bucket rates: prior1 bucket (0 / 1 / 2+) x pos group
    b1 = np.minimum(panel["prior1"].to_numpy(dtype=int), 2)
    bucket_rates = {}
    for grp in ("P", "C", "B"):
        for b in (0, 1, 2):
            m = (panel["pos_group"] == grp).to_numpy() & (b1 == b)
            if m.sum() >= 20:
                bucket_rates[f"{grp}|{b}"] = round(float(y[m].mean()), 4)

    # Missed-fraction-given-event empirical quantile grids, per position group
    qs = np.linspace(0.0, 1.0, 21)
    mf_q, mf_mean = {}, {}
    ev = panel[panel["event"] == 1]
    for grp in ("P", "C", "B"):
        v = ev.loc[ev["pos_group"] == grp, "missed_frac"].to_numpy(dtype=float)
        if len(v) < 30:
            v = ev["missed_frac"].to_numpy(dtype=float)
        v = np.clip(v, 0.0, 1.0)
        mf_q[grp] = [round(float(x), 4) for x in np.quantile(v, qs)]
        mf_mean[grp] = round(float(v.mean()), 4)
    v_all = np.clip(ev["missed_frac"].to_numpy(dtype=float), 0.0, 1.0)
    mf_q["all"] = [round(float(x), 4) for x in np.quantile(v_all, qs)]
    mf_mean["all"] = round(float(v_all.mean()), 4)

    return {
        "trained_at":   datetime.now().isoformat(timespec="seconds"),
        "train_years":  [int(s) for s in sorted(set(seasons))],
        "n_panel":      int(len(panel)),
        "base_rate":    round(float(y.mean()), 4),
        "features":     FEATURES,
        "coef":         [round(float(c), 6) for c in clf.coef_[0]],
        "intercept":    round(float(clf.intercept_[0]), 6),
        "stint_cap":    _STINT_CAP,
        "cv": {
            "auc_by_year": auc_by_year,
            "auc_pooled":  auc_pooled,
            "calibration": calib,
        },
        "bucket_rates": bucket_rates,
        "missed_frac_quantiles": mf_q,
        "missed_frac_mean":      mf_mean,
        "season_days":  SEASON_DAYS,
        "p_clamp":      [P_CLAMP_LO, P_CLAMP_HI],
    }


def train_and_save(force: bool = False) -> dict:
    """Build the panel, fit, save the JSON artifact, and return it."""
    panel = build_panel(force=force)
    if panel.empty:
        raise RuntimeError("IL panel is empty; check network / caches in data/il_history/")
    art = fit_model(panel)
    ARTIFACT_PATH.write_text(json.dumps(art, indent=1))
    print(f"[il_panel] Artifact saved to {ARTIFACT_PATH}")
    return art


_ARTIFACT_CACHE: Optional[dict] = None


def load_artifact() -> Optional[dict]:
    """Load the fitted artifact (cached); None if it has not been trained."""
    global _ARTIFACT_CACHE
    if _ARTIFACT_CACHE is None and ARTIFACT_PATH.exists():
        try:
            _ARTIFACT_CACHE = json.loads(ARTIFACT_PATH.read_text())
        except Exception as e:
            warnings.warn(f"[il_panel] Could not read {ARTIFACT_PATH}: {e}", stacklevel=2)
    return _ARTIFACT_CACHE


# ---------------------------------------------------------------------------
# Inference-time player feature index (current rosters)
# ---------------------------------------------------------------------------

def _norm_name(s: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(s))
    out = nfkd.encode("ascii", errors="ignore").decode("ascii").lower().strip()
    out = re.sub(r"\s*\(.*?\)\s*$", "", out)                 # CBS "(Batter)" tags
    out = re.sub(r"[.']", "", out)
    out = re.sub(r"\s+(jr|sr|ii|iii|iv)$", "", out).strip()  # suffixes
    return out


_PLAYER_INDEX_CACHE: Optional[dict] = None


def player_feature_index(ref: Optional[date] = None) -> dict:
    """
    {normalized_name: {"prior1", "prior2", "pos_group", "age"}} for current
    MLB players, with stint windows measured back from `ref` (default today).
    Built once per process from the on-disk caches (no network when cached).
    """
    global _PLAYER_INDEX_CACHE
    if _PLAYER_INDEX_CACHE is not None:
        return _PLAYER_INDEX_CACHE

    ref = ref or date.today()
    ref_ts = pd.Timestamp(ref)
    lo1, lo2 = ref_ts - pd.Timedelta(days=365), ref_ts - pd.Timedelta(days=730)

    try:
        recent_years = [y for y in FETCH_YEARS if y >= ref.year - 2]
        stints = load_all_stints(years=recent_years)
        players = fetch_season_players(ref.year)
        if players.empty:
            players = fetch_season_players(ref.year - 1)
    except Exception as e:
        warnings.warn(f"[il_panel] player index build failed: {e}", stacklevel=2)
        _PLAYER_INDEX_CACHE = {}
        return _PLAYER_INDEX_CACHE

    idx: dict = {}
    sidx = {pid: g for pid, g in stints.groupby("player_id")} if not stints.empty else {}
    for _, pr in players.iterrows():
        try:
            pid = int(pr["player_id"])
        except (TypeError, ValueError):
            continue
        g = sidx.get(pid)
        if g is None:
            p1 = p2 = 0
        else:
            p1 = int(((g["start"] >= lo1) & (g["start"] < ref_ts)).sum())
            p2 = int(((g["start"] >= lo2) & (g["start"] < lo1)).sum())
        idx[_norm_name(pr["player_name"])] = {
            "prior1":    p1,
            "prior2":    p2,
            "pos_group": _pos_group(pr["position"]),
            "age":       _age_at(pr["birth_date"], ref),
        }
    _PLAYER_INDEX_CACHE = idx
    return idx


def clear_caches() -> None:
    """Reset module-level caches (for tests)."""
    global _ARTIFACT_CACHE, _PLAYER_INDEX_CACHE
    _ARTIFACT_CACHE = None
    _PLAYER_INDEX_CACHE = None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    force = "--force" in sys.argv
    art = train_and_save(force=force)
    print(json.dumps({k: art[k] for k in
                      ("train_years", "n_panel", "base_rate", "coef",
                       "intercept", "cv", "bucket_rates", "missed_frac_mean")},
                     indent=2))
