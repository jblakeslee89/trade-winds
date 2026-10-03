"""Valuation methods used in the audit.

reimplements the live method (sgp_engine.compute_player_sgp +
draft_values._assign_dollars) so it can be applied to 2026 actuals and to
alternative settings, plus three alternatives: z-scores, standings points
gained (SPG) against a real AYRL standings table, and playing-time only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm as _norm

from inputs import BUDGET, HIT_SPOTS, N_TEAMS, PIT_SPOTS

TEAM_AB_FULL = 5500.0
TEAM_IP_FULL = 1440.0
BAT_CATS = ["avg", "hr", "rbi", "r", "sb"]
PIT_CATS = ["era", "whip", "w", "k", "sv"]


# ---------------------------------------------------------------------------
# Live method (SGP) reimplementation
# ---------------------------------------------------------------------------

def rate_baselines(bat: pd.DataFrame, pit: pd.DataFrame,
                   nb: int = HIT_SPOTS * N_TEAMS, np_: int = PIT_SPOTS * N_TEAMS) -> dict:
    """PA-weighted AVG of top-nb hitters by PA; IP-weighted ERA/WHIP of top-np pitchers by IP
    (same rule as sgp_engine._compute_rate_baselines)."""
    b = bat[bat["pa"].fillna(0) >= 100].nlargest(nb, "pa")
    p = pit[pit["ip"].fillna(0) >= 20].nlargest(np_, "ip")
    return {
        "avg": float((b["avg"] * b["pa"]).sum() / b["pa"].sum()),
        "era": float((p["era"] * p["ip"]).sum() / p["ip"].sum()),
        "whip": float((p["whip"] * p["ip"]).sum() / p["ip"].sum()),
    }


def sgp_batting(df: pd.DataFrame, denoms: dict, base: dict,
                team_ab: float = TEAM_AB_FULL, avg_weight: str = "ab") -> pd.DataFrame:
    """avg_weight='pa' reproduces the draft-day code (AVG impact weighted by
    PA, fixed in commit bb3f702); 'ab' is the current live rule."""
    out = pd.DataFrame(index=df.index)
    if avg_weight == "pa":
        ab = df["pa"].fillna(0)
    else:
        ab = df["ab"].fillna(0) if "ab" in df else df["pa"].fillna(0) * 0.9
        ab = ab.where(ab > 0, df["pa"].fillna(0) * 0.9)
    out["sgp_avg"] = ((df["avg"].fillna(0) - base["avg"]) * ab / team_ab / denoms["avg"]).where(ab > 0, 0.0)
    for c in ["hr", "rbi", "r", "sb"]:
        out[f"sgp_{c}"] = df[c].fillna(0) / denoms[c]
    out["total_sgp"] = out.sum(axis=1)
    return out


def sgp_pitching(df: pd.DataFrame, denoms: dict, base: dict,
                 team_ip: float = TEAM_IP_FULL) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    ip = df["ip"].fillna(0)
    out["sgp_era"] = ((base["era"] - df["era"].fillna(base["era"])) * ip / team_ip / denoms["era"])
    out["sgp_whip"] = ((base["whip"] - df["whip"].fillna(base["whip"])) * ip / team_ip / denoms["whip"])
    for c in ["w", "k", "sv"]:
        out[f"sgp_{c}"] = df[c].fillna(0) / denoms[c]
    out["total_sgp"] = out.sum(axis=1)
    return out


def assign_dollars(metric: pd.Series, pool: float, n_spots: int, clip: bool = True) -> pd.Series:
    """Tool rule: replacement = (n+1)th best, $1 per rostered spot, the rest
    split in proportion to above-replacement metric. Sub-replacement = $0.
    clip=False extends the same $/unit slope below replacement (negative $)."""
    s = metric.sort_values(ascending=False)
    repl = s.iloc[min(n_spots, len(s) - 1)]
    above = (metric - repl)
    tot = above.clip(lower=0).sum()
    rate = (pool - n_spots) / tot if tot > 0 else 0.0
    dollars = 1.0 + above * rate
    if clip:
        dollars = dollars.where(above > 0, 0.0)
    return dollars


def dollars_per_unit(metric: pd.Series, pool: float, n_spots: int) -> tuple[float, float]:
    s = metric.sort_values(ascending=False)
    repl = s.iloc[min(n_spots, len(s) - 1)]
    tot = (metric - repl).clip(lower=0).sum()
    return (pool - n_spots) / tot, float(repl)


def value_sgp(bat: pd.DataFrame, pit: pd.DataFrame, denoms: dict, base: dict,
              hit_pct: float = 0.67, nb: int = HIT_SPOTS * N_TEAMS,
              np_: int = PIT_SPOTS * N_TEAMS, team_ab: float = TEAM_AB_FULL,
              team_ip: float = TEAM_IP_FULL, clip: bool = True,
              joint: bool = False, avg_weight: str = "ab") -> pd.DataFrame:
    """Return one frame with side, total_sgp, per-cat sgp, dollars.
    joint=True allocates one combined pool in proportion to above-replacement
    SGP (replacement set per side), so the hitter/pitcher split is implied by
    the data instead of fixed."""
    total = BUDGET * N_TEAMS
    b = bat.copy()
    p = pit.copy()
    b = pd.concat([b, sgp_batting(b, denoms, base, team_ab, avg_weight)], axis=1)
    p = pd.concat([p, sgp_pitching(p, denoms, base, team_ip)], axis=1)
    b["side"], p["side"] = "batting", "pitching"
    if not joint:
        b["dollars"] = assign_dollars(b["total_sgp"], total * hit_pct, nb, clip)
        p["dollars"] = assign_dollars(p["total_sgp"], total * (1 - hit_pct), np_, clip)
    else:
        rb = b["total_sgp"].sort_values(ascending=False).iloc[nb]
        rp = p["total_sgp"].sort_values(ascending=False).iloc[np_]
        ab_, ap_ = b["total_sgp"] - rb, p["total_sgp"] - rp
        tot = ab_.clip(lower=0).sum() + ap_.clip(lower=0).sum()
        rate = (total - nb - np_) / tot
        b["dollars"] = 1 + ab_ * rate
        p["dollars"] = 1 + ap_ * rate
        if clip:
            b.loc[ab_ <= 0, "dollars"] = 0.0
            p.loc[ap_ <= 0, "dollars"] = 0.0
    return pd.concat([b, p], ignore_index=True)


def implied_hit_share(bat_sgp: pd.Series, pit_sgp: pd.Series,
                      nb: int = HIT_SPOTS * N_TEAMS, np_: int = PIT_SPOTS * N_TEAMS) -> float:
    """Share of all auction dollars hitters should get if a standings point is
    worth the same price in both pools: $1 per spot plus discretionary dollars
    in proportion to above-replacement SGP."""
    rb = bat_sgp.sort_values(ascending=False).iloc[nb]
    rp = pit_sgp.sort_values(ascending=False).iloc[np_]
    ah = (bat_sgp - rb).clip(lower=0).sum()
    ap = (pit_sgp - rp).clip(lower=0).sum()
    total = BUDGET * N_TEAMS
    disc = total - nb - np_
    return (nb + disc * ah / (ah + ap)) / total


# ---------------------------------------------------------------------------
# z-score method
# ---------------------------------------------------------------------------

def value_zscore(bat: pd.DataFrame, pit: pd.DataFrame, hit_pct: float = 0.67,
                 nb: int = HIT_SPOTS * N_TEAMS, np_: int = PIT_SPOTS * N_TEAMS,
                 seed_rank: pd.Series | None = None) -> pd.DataFrame:
    """Standard z-score valuation: z per category against the top-N pool
    (rate stats as volume-weighted impact), summed, replacement at N+1,
    same dollar allocation. Two passes so the reference pool is the method's
    own top N."""
    total = BUDGET * N_TEAMS

    def _z(df, cats, n, side):
        d = df.copy()
        if side == "batting":
            ab = d["ab"].fillna(d["pa"].fillna(0) * 0.9)
            d["_ab"] = ab
        top = d.nlargest(n, "pa" if side == "batting" else "ip")
        for _ in range(2):
            if side == "batting":
                lg = (top["avg"] * top["_ab"]).sum() / top["_ab"].sum()
                d["_avg_imp"] = (d["avg"].fillna(lg) - lg) * d["_ab"]
                top = top.assign(_avg_imp=(top["avg"] - lg) * top["_ab"])
                comps = {"_avg_imp": d["_avg_imp"]}
                refs = {"_avg_imp": top["_avg_imp"]}
                for c in ["hr", "rbi", "r", "sb"]:
                    comps[c], refs[c] = d[c].fillna(0), top[c]
            else:
                lge = (top["era"] * top["ip"]).sum() / top["ip"].sum()
                lgw = (top["whip"] * top["ip"]).sum() / top["ip"].sum()
                comps = {"_era": (lge - d["era"].fillna(lge)) * d["ip"].fillna(0),
                         "_whip": (lgw - d["whip"].fillna(lgw)) * d["ip"].fillna(0)}
                refs = {"_era": (lge - top["era"]) * top["ip"],
                        "_whip": (lgw - top["whip"]) * top["ip"]}
                for c in ["w", "k", "sv"]:
                    comps[c], refs[c] = d[c].fillna(0), top[c]
            z = sum((comps[c] - refs[c].mean()) / refs[c].std(ddof=0) for c in comps)
            d["total_z"] = z
            top = d.loc[z.nlargest(n).index]
        return d

    b = _z(bat, BAT_CATS, nb, "batting")
    p = _z(pit, PIT_CATS, np_, "pitching")
    b["side"], p["side"] = "batting", "pitching"
    b["dollars"] = assign_dollars(b["total_z"], total * hit_pct, nb)
    p["dollars"] = assign_dollars(p["total_z"], total * (1 - hit_pct), np_)
    return pd.concat([b, p], ignore_index=True)


# ---------------------------------------------------------------------------
# Standings points gained (SPG) against real AYRL standings tables
# ---------------------------------------------------------------------------

def _team_shape(st: pd.DataFrame, team_ab: float, team_ip: float) -> dict:
    """Average team in a standings table, expressed in components so that a
    player can be swapped in (rate stats via H/AB, ER/IP, baserunners/IP)."""
    m = st[BAT_CATS + PIT_CATS].mean()
    return {
        "hr": m["hr"], "rbi": m["rbi"], "r": m["r"], "sb": m["sb"],
        "ab": team_ab, "h": m["avg"] * team_ab,
        "w": m["w"], "k": m["k"], "sv": m["sv"],
        "ip": team_ip, "er": m["era"] * team_ip / 9.0, "wh": m["whip"] * team_ip,
    }


def spg_points(bat: pd.DataFrame, pit: pd.DataFrame, tables: list[tuple[pd.DataFrame, float, float]],
               sigma: dict) -> tuple[pd.Series, pd.Series]:
    """Expected roto points an average team gains by filling one slot with the
    player instead of leaving it empty (a 1/14 or 1/9 share of the average
    team's production is removed first). Points use a smoothed rank:
    1 + sum_j Phi((x - x_j)/sigma_c) over the other teams, rescaled to a
    12-team scale and averaged over the reference tables."""
    bat_pts = np.zeros(len(bat))
    pit_pts = np.zeros(len(pit))
    for st, tab, tip in tables:
        n = len(st)
        scale = (N_TEAMS - 1) / (n - 1)
        t = _team_shape(st, tab, tip)
        # batting
        keep = 1 - 1 / HIT_SPOTS
        ab = bat["ab"].fillna(bat["pa"].fillna(0) * 0.9).values
        h = bat["avg"].fillna(0).values * ab
        x = {c: t[c] * keep + bat[c].fillna(0).values for c in ["hr", "rbi", "r", "sb"]}
        x["avg"] = (t["h"] * keep + h) / (t["ab"] * keep + ab)
        for c in BAT_CATS:
            others = st[c].values
            pts = _norm.cdf((x[c][:, None] - others[None, :]) / sigma[c]).sum(axis=1)
            bat_pts += pts * scale
        # pitching
        keep = 1 - 1 / PIT_SPOTS
        ip = pit["ip"].fillna(0).values
        er = pit["era"].fillna(0).values * ip / 9.0
        wh = pit["whip"].fillna(0).values * ip
        y = {c: t[c] * keep + pit[c].fillna(0).values for c in ["w", "k", "sv"]}
        y["era"] = 9.0 * (t["er"] * keep + er) / (t["ip"] * keep + ip)
        y["whip"] = (t["wh"] * keep + wh) / (t["ip"] * keep + ip)
        for c in PIT_CATS:
            others = st[c].values
            d = (y[c][:, None] - others[None, :]) / sigma[c]
            if c in ("era", "whip"):
                d = -d
            pit_pts += _norm.cdf(d).sum(axis=1) * scale
    k = len(tables)
    return pd.Series(bat_pts / k, index=bat.index), pd.Series(pit_pts / k, index=pit.index)


def value_spg(bat: pd.DataFrame, pit: pd.DataFrame, tables, sigma: dict,
              nb: int = HIT_SPOTS * N_TEAMS, np_: int = PIT_SPOTS * N_TEAMS) -> pd.DataFrame:
    """SPG dollars: one joint pool, dollars in proportion to points above each
    side's replacement level (so the hitter/pitcher split is implied)."""
    bp, pp = spg_points(bat, pit, tables, sigma)
    b = bat.copy()
    p = pit.copy()
    b["spg"], p["spg"] = bp, pp
    b["side"], p["side"] = "batting", "pitching"
    rb = bp.sort_values(ascending=False).iloc[nb]
    rp = pp.sort_values(ascending=False).iloc[np_]
    b["spg_ar"], p["spg_ar"] = bp - rb, pp - rp
    tot = b["spg_ar"].clip(lower=0).sum() + p["spg_ar"].clip(lower=0).sum()
    rate = (BUDGET * N_TEAMS - nb - np_) / tot
    for d in (b, p):
        d["dollars"] = np.where(d["spg_ar"] > 0, 1 + d["spg_ar"] * rate, 0.0)
        d["dollars_raw"] = 1 + d["spg_ar"] * rate
    return pd.concat([b, p], ignore_index=True)


# ---------------------------------------------------------------------------
# Roto scoring
# ---------------------------------------------------------------------------

def roto_points(totals: pd.DataFrame) -> pd.DataFrame:
    """Rank teams per category (ties split), 12 -> 1 for 12 teams."""
    pts = pd.DataFrame(index=totals.index)
    for c in BAT_CATS + PIT_CATS:
        asc = c in ("era", "whip")
        pts[c] = totals[c].rank(ascending=asc, method="average")
        if not asc:
            pts[c] = totals[c].rank(ascending=True, method="average")
        else:
            pts[c] = totals[c].rank(ascending=False, method="average")
    pts["batting_pts"] = pts[BAT_CATS].sum(axis=1)
    pts["pitching_pts"] = pts[PIT_CATS].sum(axis=1)
    pts["total_pts"] = pts["batting_pts"] + pts["pitching_pts"]
    return pts
