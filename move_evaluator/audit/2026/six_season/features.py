"""
features.py: what was knowable about a player on the day of a move, and what
he did afterwards, for every add and drop in the 2021 to 2026 logs.

For each player-date it builds, per category and in SGP:
  real   realized rest-of-season line (move date through season end)
  proj   the stand-in projection, prorated to the calendar days left
  pace   season-to-date stats carried forward at the same pace (the model's
         pace_ros_line)
  ratey  season-to-date rates on the projection's playing time (saves from
         the projection)
  voly   the projection's rates on season-to-date playing time, with saves
         at the season-to-date pace (playing time and role, no rates)
  use14, use21, use30
         the projection's rates on the playing time of the last 14, 21 or
         30 days, with saves at that window's pace
  usey14, usey21, usey30
         season-to-date rates on that same recent playing time
plus the samples the candidate rules need.

The estimators at the bottom are the rules under test. blend_est() is the
shipped rule in move_value.py (pace_weight and blend_sgp) with its two
constants exposed.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

import data_layer as dl
from standin import StandIn

USE_WINDOWS = (14, 21, 30)
CATS = {"batting": dl.BAT_CATS, "pitching": dl.PIT_CATS}


class Ctx:
    def __init__(self, base_mode: str = "season", verbose: bool = True, den: dict | None = None,
                 team: tuple | None = None):
        self.tx = dl.load_transactions()
        self.dir = dl.Directory()
        self.ids, self.id_report = dl.resolve_ids(self.tx, self.dir)
        triples = sorted({(pid, "hitting" if s == "batting" else "pitching", y)
                          for (y, k, s), pid in self.ids.items()})
        self.logs, self.failed = dl.fetch_logs(triples)
        self.n_teams = {y: dl.league_teams(y) for y in dl.YEARS}
        self.base = {y: (dl.season_baselines(y, self.n_teams[y]) if base_mode == "season"
                         else dict(dl.ENGINE_FALLBACK_BASE)) for y in dl.YEARS}
        self.sgp = {y: dl.SGP(self.base[y], den, *(team or (None, None))) for y in dl.YEARS}
        self.proj = StandIn(self.dir)
        self.moves = dl.build_moves(self.tx)
        if verbose:
            print(f"[data] {len(self.tx)} transaction rows, {len(self.ids)} player-seasons matched, "
                  f"{len(self.logs)} game logs, {len(self.failed)} failed fetches")

    def log(self, year: int, k: str, side: str):
        pid = self.ids.get((year, k, side))
        if pid is None:
            return None, None
        return pid, self.logs.get((pid, "hitting" if side == "batting" else "pitching", year))

    # ------------------------------------------------------------------
    def player_date(self, year: int, k: str, side: str, d, tag: str = "P") -> dict | None:
        pid, gl = self.log(year, k, side)
        if pid is None or gl is None:
            return None
        S = self.sgp[year]
        cats = CATS[side]
        start, end = dl.season_dates(year)
        el = dl.frac_elapsed(year, d)
        rem = 1.0 - el
        days_left = max(0, (end - d).days + 1)
        vol = "pa" if side == "batting" else "ip"

        ytd = dl.to_line(gl.window(None, d), side)
        ros = dl.to_line(gl.window(d, None), side)
        full = self.proj.line(pid, side, year, tag)
        proj = dl.scale_line(full, rem, side)
        pace = dl.scale_line(ytd, rem / el, side) if el > 0 else dl.EMPTY[side]

        # season-to-date rates on the projection's playing time; the save
        # total stays the projection's (saves are role, not a rate)
        if ytd[vol] > 0:
            ratey = dl.scale_line(ytd, proj[vol] / ytd[vol], side)
            if side == "pitching":
                ratey["sv"] = proj["sv"]
        else:
            ratey = proj

        def on_volume(v: float, sv: float | None) -> dict:
            """The projection's rates on v PA or IP; saves set directly."""
            ln = dl.scale_line(proj, (v / proj[vol]) if proj[vol] > 0 else 0.0, side)
            if side == "pitching" and sv is not None:
                ln["sv"] = sv
            return ln

        # the projection's rates on season-to-date playing time and role
        voly = on_volume(pace[vol], pace.get("sv")) if (el > 0 and ytd[vol] > 0) else proj

        def vec(line):
            c = S.cats(line, side)
            return np.array([c[x] for x in cats])

        out = dict(pid=pid, year=year, side=side, has_hist=self.proj.has_history(pid, side, year),
                   elapsed=el, rem=rem, days_left=days_left, sample=ytd[vol],
                   vol_proj=proj[vol], vol_real=ros[vol],
                   real=vec(ros), proj=vec(proj), pace=vec(pace), ratey=vec(ratey), voly=vec(voly),
                   games_season=len(gl.ords))
        days_in = max(0, (d - start).days)
        for n in USE_WINDOWS:
            w = dl.to_line(gl.window(d - timedelta(days=n), d), side)
            days = min(n, days_in)
            out[f"use{n}_vol"] = w[vol]
            if days >= 7:
                # last n days carried over the days left
                f = days_left / days
                out[f"use{n}"] = vec(on_volume(w[vol] * f, w.get("sv", 0.0) * f))
                # the same playing time and saves, with season-to-date rates
                if ytd[vol] > 0:
                    ln = dl.scale_line(ytd, w[vol] * f / ytd[vol], side)
                    if side == "pitching":
                        ln["sv"] = w.get("sv", 0.0) * f
                    out[f"usey{n}"] = vec(ln)
                else:
                    out[f"usey{n}"] = out[f"use{n}"]
            else:
                # under a week of season: nothing to read, keep the projection
                out[f"use{n}"] = out["proj"]
                out[f"usey{n}"] = out["proj"]
        return out


# ---------------------------------------------------------------------------
# Frames
# ---------------------------------------------------------------------------
SCALARS = ["pid", "has_hist", "elapsed", "rem", "days_left", "sample", "vol_proj", "vol_real",
           "games_season"] + [f"use{n}_vol" for n in USE_WINDOWS]
MATS = ["real", "proj", "pace", "ratey", "voly"] + [f"use{n}" for n in USE_WINDOWS] + [f"usey{n}" for n in USE_WINDOWS]


class Panel:
    """Scalar columns in .df, per-category matrices (n x 5) in .m."""

    def __init__(self, df: pd.DataFrame, m: dict):
        self.df = df.reset_index(drop=True)
        self.m = m

    def __len__(self):
        return len(self.df)

    def take(self, idx) -> "Panel":
        idx = np.asarray(idx)
        return Panel(self.df.iloc[idx], {k: v[idx] for k, v in self.m.items()})

    def mask(self, mk) -> "Panel":
        return self.take(np.flatnonzero(np.asarray(mk)))


def month_label(d) -> str:
    m = d.month
    return {3: "Mar-Apr", 4: "Mar-Apr", 5: "May", 6: "Jun", 7: "Jul", 8: "Aug"}.get(m, "Sep-Oct")


def build_player_dates(ctx: Ctx) -> Panel:
    """Every Add and Drop in the logs, one row per player-date."""
    rows, mats = [], {k: [] for k in MATS}
    acts = ctx.tx[ctx.tx.action.isin(["Add", "Drop"])]
    for r in acts.itertuples():
        f = ctx.player_date(r.year, r.key, r.side, r.date, r.pos)
        if f is None:
            continue
        rows.append(dict(txn_id=r.txn_id, year=r.year, date=r.date, team=r.team, player=r.player,
                         side=r.side, action=r.action, month=month_label(r.date),
                         bid=(int(r.bid) if r.bid is not None and not pd.isna(r.bid) else 0),
                         **{s: f[s] for s in SCALARS}))
        for k in MATS:
            mats[k].append(f[k])
    return Panel(pd.DataFrame(rows), {k: np.vstack(v) for k, v in mats.items()})


def build_swaps(ctx: Ctx, pdt: Panel) -> tuple[pd.DataFrame, Panel, Panel]:
    """Swaps (one Add and one Drop in a CBS transaction) with both players
    scored. Returns the swap table and the aligned in / out panels."""
    df = pdt.df
    ins = {(t, p): i for i, (t, p, a) in enumerate(zip(df.txn_id, df.player, df.action)) if a == "Add"}
    outs = {(t, p): i for i, (t, p, a) in enumerate(zip(df.txn_id, df.player, df.action)) if a == "Drop"}
    rows, ii, oo = [], [], []
    for mv in ctx.moves[ctx.moves.kind == "swap"].itertuples():
        i, o = ins.get((mv.txn_id, mv.player_in)), outs.get((mv.txn_id, mv.player_out))
        if i is None or o is None:
            continue
        rows.append(dict(txn_id=mv.txn_id, year=mv.year, date=mv.date, team=mv.team, bid=mv.bid,
                         player_in=mv.player_in, player_out=mv.player_out,
                         in_side=mv.in_side, out_side=mv.out_side, month=month_label(mv.date),
                         cluster=f"{mv.year}|{mv.team}"))
        ii.append(i)
        oo.append(o)
    sw = pd.DataFrame(rows)
    pin, pout = pdt.take(ii), pdt.take(oo)
    sw["realized_in"] = pin.m["real"].sum(1)
    sw["realized_out"] = pout.m["real"].sum(1)
    sw["y"] = sw.realized_in - sw.realized_out
    return sw, pin, pout


def build_adds(ctx: Ctx) -> pd.DataFrame:
    """Every Add with what the player produced while on that roster."""
    rows = []
    txy = {y: g for y, g in ctx.tx.groupby("year")}
    for mv in ctx.moves.itertuples():
        pid, gl = ctx.log(mv.year, mv.in_key, mv.in_side)
        if pid is None or gl is None:
            continue
        start, end = dl.season_dates(mv.year)
        te = dl.tenure_end(txy[mv.year], mv.team, mv.in_key, mv.date, end)
        S = ctx.sgp[mv.year]
        ten = S.total(dl.to_line(gl.window(mv.date, te), mv.in_side), mv.in_side)
        ros = S.total(dl.to_line(gl.window(mv.date, None), mv.in_side), mv.in_side)
        last = min(te, end + timedelta(days=1))
        rows.append(dict(year=mv.year, date=mv.date, team=mv.team, player=mv.player_in, side=mv.in_side,
                         bid=mv.bid, kind=mv.kind, month=mv.date.month,
                         weeks_left=dl.weeks_left(mv.year, mv.date),
                         weeks_held=max(0.0, (last - max(mv.date, start)).days / 7.0),
                         sgp_tenure=ten, sgp_ros=ros, cluster=f"{mv.year}|{mv.team}"))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Rules under test (player-level estimates of rest-of-season SGP)
# ---------------------------------------------------------------------------
def pace_w(p: Panel, wmax: float, full_bat: float | None, full_pit: float | None,
           floor: tuple | None = None) -> np.ndarray:
    """move_value.pace_weight: wmax x min(1, sample / full). full=None means
    a flat weight for anyone with a season-to-date line. floor=(PA, IP)
    zeroes the weight below that sample, which is what the live tool does
    today because its year-to-date file is fetched with a 50 PA / 10 IP minimum."""
    smp = p.df["sample"].values
    bat = p.df.side.values == "batting"
    if full_bat is None:
        w = np.where(smp > 0, wmax, 0.0)
    else:
        w = wmax * np.clip(smp / np.where(bat, full_bat, full_pit), 0.0, 1.0)
    if floor is not None:
        w = np.where(smp < np.where(bat, floor[0], floor[1]), 0.0, w)
    return w


def blend_cats(p: Panel, wmax=0.5, full_bat=100.0, full_pit=30.0, cat_w: dict | None = None,
               source: str = "pace", floor: tuple | None = None) -> np.ndarray:
    """move_value.blend_sgp per category: (1 - w) projection + w source.
    source="pace" is the shipped rule; the other sources (voly, ratey,
    use14, use21, use30) swap in a different season-to-date estimate.
    cat_w optionally scales the weight by category (name -> multiplier)."""
    w = pace_w(p, wmax, full_bat, full_pit, floor)[:, None] * np.ones((1, 5))
    if cat_w is not None:
        mult = np.array([[cat_w.get(c, 1.0) for c in CATS[s]] for s in p.df.side.values])
        w = np.clip(w * mult, 0.0, 1.0)
    return (1 - w) * p.m["proj"] + w * p.m[source]


def blend_est(p: Panel, wmax=0.5, full_bat=100.0, full_pit=30.0, cat_w: dict | None = None,
              source: str = "pace", floor: tuple | None = None) -> np.ndarray:
    return blend_cats(p, wmax, full_bat, full_pit, cat_w, source, floor).sum(1)
