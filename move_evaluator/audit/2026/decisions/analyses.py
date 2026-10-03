"""
analyses.py: the four quantitative questions of the 2026 decision-tools audit.

Q1 Trade Winds decision ledger (adds, drops, trades): tool estimate at the
   time vs realized rest-of-season value.
Q2 League-wide adds: does the pre-move estimate track realized value, and
   does it beat a naive YTD-pace baseline?
Q3 Marginal standings points vs raw SGP verdicts.
Q4 Closer depth chart accuracy and where saves came from.

All value figures are rest-of-season SGP (standings-gain points) computed
with the project's own denominators and rate baselines, so 1.0 SGP is
roughly one roto point when no category is locked.
"""
from __future__ import annotations

import json
from datetime import date

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

import data_layer as dl

BAND = 0.5


def band(x: float) -> str:
    if x is None or pd.isna(x):
        return "n/a"
    return "pos" if x >= BAND else ("neg" if x <= -BAND else "neutral")


def sgn(x):
    if x is None or pd.isna(x):
        return 0
    return 1 if x > 0 else (-1 if x < 0 else 0)


class Ctx:
    """Loads everything once."""

    def __init__(self):
        self.tx = dl.load_transactions()
        self.moves = dl.build_moves(self.tx)
        self.trades = dl.build_trades(self.tx)
        ids = dl.build_id_map()
        names = {r.key: r.player for r in self.tx.itertuples()}
        self.ids = dl.resolve_missing_ids(names, ids)
        self.sgp = dl.SGP()
        self.pre = dl.preseason_blend()
        self.ros = {d: dl.ros_snapshot(d) for d in dl.ROS_SNAPSHOTS}
        self.final = dl.load_final_standings()
        self.fc = dl.load_forecast_snapshots()
        self._gl = {}

    # -- stats ------------------------------------------------------------
    def gl(self, k: str, side: str) -> pd.DataFrame:
        pid = self.ids.get(k)
        if pid is None:
            return pd.DataFrame()
        grp = "hitting" if side == "batting" else "pitching"
        kk = (pid, grp)
        if kk not in self._gl:
            self._gl[kk] = dl.fetch_gamelog(pid, grp)
        return self._gl[kk]

    def realized(self, k, side, start, end=None) -> dict:
        if not k:
            return dl._empty_line(side)
        return dl.window_line(self.gl(k, side), side, start, end)

    def ytd_pace(self, k, side, d) -> dict:
        line = self.realized(k, side, dl.SEASON_START, d)
        el = dl.season_frac_elapsed(d)
        if el <= 0:
            return dl._empty_line(side)
        return dl.scale_line(line, dl.season_frac_remaining(d) / el)

    def est_default(self, k, side, d):
        """Full-season (preseason) blend, the evaluator's default mode,
        scaled to the remaining season so magnitudes are comparable."""
        line = self.pre[side].get(k) if k else None
        if line is None:
            return None
        return dl.scale_line(line, dl.season_frac_remaining(d))

    def est_ros(self, k, side, d):
        if not k:
            return None
        line, _src = dl.ros_estimate(k, side, d, self.pre, self.ros)
        return line

    def S(self, line, side) -> float:
        return np.nan if line is None else self.sgp.total(line, side)

    # -- standings --------------------------------------------------------
    @staticmethod
    def apply_delta(cats: dict, add: list, sub: list) -> dict:
        """Apply player stat lines to a team's category totals.
        add/sub: lists of (line, side). Rate stats recombined with
        representative team volumes (5500 AB, 1440 IP, league_config)."""
        out = dict(cats)
        AB, IP = 5500.0, 1440.0
        H = out["avg"] * AB
        ER = out["era"] * IP / 9.0
        WH = out["whip"] * IP
        ab, ip = AB, IP
        for lines, s in ((add, 1), (sub, -1)):
            for line, side in lines:
                if line is None:
                    continue
                if side == "batting":
                    lab = float(line.get("ab") or 0)
                    avg = line.get("avg")
                    lh = (avg * lab) if (avg is not None and not pd.isna(avg)) else 0.0
                    ab += s * lab
                    H += s * lh
                    for c in ("hr", "r", "rbi", "sb"):
                        v = line.get(c)
                        out[c] += s * (0.0 if v is None or pd.isna(v) else float(v))
                else:
                    lip = float(line.get("ip") or 0)
                    era, whip = line.get("era"), line.get("whip")
                    ip += s * lip
                    if lip and era is not None and not pd.isna(era):
                        ER += s * era * lip / 9.0
                    if lip and whip is not None and not pd.isna(whip):
                        WH += s * whip * lip
                    for c in ("w", "k", "sv"):
                        v = line.get(c)
                        out[c] += s * (0.0 if v is None or pd.isna(v) else float(v))
        out["avg"] = H / ab if ab else out["avg"]
        out["era"] = 9 * ER / ip if ip else out["era"]
        out["whip"] = WH / ip if ip else out["whip"]
        return out

    def points_delta(self, table: dict, team: str, add: list, sub: list) -> tuple[float, dict]:
        """Change in team's total roto points if add/sub are applied to its
        category totals, others fixed. Returns (total delta, per-cat)."""
        base = dl.roto_points(table)[team]
        t2 = dict(table)
        t2[team] = self.apply_delta(table[team], add, sub)
        new = dl.roto_points(t2)[team]
        per = {c: new[c] - base[c] for c in dl.ALL_CATS}
        return float(sum(per.values())), per

    def fc_at(self, d: date):
        ds = [x for x in sorted(self.fc) if x <= d]
        return (ds[-1], self.fc[ds[-1]]) if ds else (None, None)


# ---------------------------------------------------------------------------
# Tenure helper (Trade Winds ledger)
# ---------------------------------------------------------------------------
def tenure_end(ctx: Ctx, team: str, k: str, start: date) -> date:
    t = ctx.tx
    later = t[(t.key == k) & (t.date > start)]
    for r in later.itertuples():
        if r.team == team and r.action == "Drop":
            return r.date
        if r.team != team and r.action in ("Trade", "Add"):
            return r.date
    return dl.SEASON_END


def classify_miss(ctx: Ctx, k, side, d, est_line, real_line) -> str:
    """Why a projection missed: playing time, closer role, or performance."""
    if est_line is None:
        return "not in projections"
    if side == "batting":
        ev, rv = float(est_line.get("ab") or 0), float(real_line.get("ab") or 0)
    else:
        ev, rv = float(est_line.get("ip") or 0), float(real_line.get("ip") or 0)
        esv, rsv = float(est_line.get("sv") or 0), float(real_line.get("sv") or 0)
        if abs(esv - rsv) >= 5:
            return "closer role change"
    if ev > 0 and rv < 0.5 * ev:
        return "playing time / injury"
    if ev > 0 and rv > 1.6 * ev:
        return "playing time (more than projected)"
    return "performance (rates)"


# ---------------------------------------------------------------------------
# Q1 and Q2: moves
# ---------------------------------------------------------------------------
def score_moves(ctx: Ctx) -> pd.DataFrame:
    rows = []
    for m in ctx.moves.itertuples():
        d = m.date
        side = m.in_side
        e_def_in = ctx.est_default(m.in_key, side, d)
        e_ros_in = ctx.est_ros(m.in_key, side, d)
        r_in = ctx.realized(m.in_key, side, d)
        y_in = ctx.ytd_pace(m.in_key, side, d)
        row = dict(date=d, team=m.team, kind=m.kind, player_in=m.player_in, side=side, bid=m.bid,
                   player_out=m.player_out, il_player=m.il_player,
                   in_found_default=e_def_in is not None, in_found_ros=e_ros_in is not None,
                   est_default_in=ctx.S(e_def_in, side), est_ros_in=ctx.S(e_ros_in, side),
                   ytd_pace_in=ctx.S(y_in, side), realized_in=ctx.S(r_in, side),
                   in_mlb_id=ctx.ids.get(m.in_key))
        row["miss_cause_in"] = classify_miss(ctx, m.in_key, side, d, e_ros_in, r_in)
        if m.kind == "swap":
            oside = m.out_side
            e_def_out = ctx.est_default(m.out_key, oside, d)
            e_ros_out = ctx.est_ros(m.out_key, oside, d)
            r_out = ctx.realized(m.out_key, oside, d)
            y_out = ctx.ytd_pace(m.out_key, oside, d)
            row.update(out_side=oside, out_found_default=e_def_out is not None,
                       est_default_out=ctx.S(e_def_out, oside), est_ros_out=ctx.S(e_ros_out, oside),
                       ytd_pace_out=ctx.S(y_out, oside), realized_out=ctx.S(r_out, oside))
            row["miss_cause_out"] = classify_miss(ctx, m.out_key, oside, d, e_ros_out, r_out)
            # Missing projection = the tool showed 0 SGP for that player
            row["est_default_delta"] = np.nan_to_num(row["est_default_in"]) - np.nan_to_num(row["est_default_out"])
            row["est_ros_delta"] = np.nan_to_num(row["est_ros_in"]) - np.nan_to_num(row["est_ros_out"])
            row["ytd_delta"] = row["ytd_pace_in"] - row["ytd_pace_out"]
            row["realized_delta"] = row["realized_in"] - row["realized_out"]
            # realized standings points on the final table (full ROS window)
            if m.team in ctx.final:
                pdl, _ = ctx.points_delta(ctx.final, m.team, add=[], sub=[(r_in, side)])
                pdl2, _ = ctx.points_delta(ctx.final, m.team, add=[(r_out, oside)], sub=[(r_in, side)])
                row["realized_pts_delta"] = -pdl2   # final minus counterfactual
            # tenure window for the team's actual gain
            te = tenure_end(ctx, m.team, m.in_key, d)
            rin_t = ctx.realized(m.in_key, side, d, te)
            rout_t = ctx.realized(m.out_key, oside, d, te)
            row["tenure_end"] = te
            row["tenure_delta"] = ctx.S(rin_t, side) - ctx.S(rout_t, oside)
            # projected marginal points (Q3), from the weekly forecast snapshot
            fd, table = ctx.fc_at(d)
            if table is not None and m.team in table:
                mp, _ = ctx.points_delta(table, m.team, add=[(e_ros_in, side)], sub=[(e_ros_out, oside)])
                row["fc_date"] = fd
                row["proj_marginal_pts"] = mp
        else:
            te = tenure_end(ctx, m.team, m.in_key, d)
            row["tenure_end"] = te
            row["tenure_delta"] = ctx.S(ctx.realized(m.in_key, side, d, te), side)
            row["realized_delta"] = row["realized_in"]
            row["est_default_delta"] = row["est_default_in"]
            row["est_ros_delta"] = row["est_ros_in"]
            row["ytd_delta"] = row["ytd_pace_in"]
            fd, table = ctx.fc_at(d)
            if table is not None and m.team in table:
                mp, _ = ctx.points_delta(table, m.team, add=[(e_ros_in, side)], sub=[])
                row["fc_date"] = fd
                row["proj_marginal_pts"] = mp
            if m.team in ctx.final:
                pdl, _ = ctx.points_delta(ctx.final, m.team, add=[], sub=[(r_in, side)])
                row["realized_pts_delta"] = -pdl
        rows.append(row)
    return pd.DataFrame(rows)


def score_drops(ctx: Ctx, team: str) -> pd.DataFrame:
    """Stand-alone drops (no add in the same CBS transaction)."""
    t = ctx.tx
    rows = []
    for tid, g in t[t.team == team].groupby("txn_id"):
        if (g.action == "Add").any():
            continue
        for r in g[g.action == "Drop"].itertuples():
            e = ctx.est_ros(r.key, r.side, r.date)
            real = ctx.realized(r.key, r.side, r.date)
            rows.append(dict(date=r.date, player=r.player, side=r.side,
                             est_ros_lost=ctx.S(e, r.side), realized_lost=ctx.S(real, r.side)))
    return pd.DataFrame(rows)


def score_trades(ctx: Ctx) -> pd.DataFrame:
    rows = []
    for tr in ctx.trades:
        d = tr["date"]
        for team, recv, rk, rs, give, gk, gs in (
            (tr["team_a"], tr["recv_a"], tr["recv_a_keys"], tr["recv_a_side"], tr["recv_b"], tr["recv_b_keys"], tr["recv_b_side"]),
            (tr["team_b"], tr["recv_b"], tr["recv_b_keys"], tr["recv_b_side"], tr["recv_a"], tr["recv_a_keys"], tr["recv_a_side"]),
        ):
            if not team:
                continue
            def tot(keys, sides, fn):
                vals = [ctx.S(fn(k, s, d), s) for k, s in zip(keys, sides)]
                return float(np.nansum(vals))
            est_def = tot(rk, rs, ctx.est_default) - tot(gk, gs, ctx.est_default)
            est_ros = tot(rk, rs, ctx.est_ros) - tot(gk, gs, ctx.est_ros)
            real = tot(rk, rs, lambda k, s, dd: ctx.realized(k, s, dd)) - tot(gk, gs, lambda k, s, dd: ctx.realized(k, s, dd))
            row = dict(date=d, team=team, received=", ".join(recv), gave=", ".join(give) or "(units/none)",
                       est_default_delta=est_def, est_ros_delta=est_ros, realized_delta=real)
            if team in ctx.final:
                add = [(ctx.realized(k, s, d), s) for k, s in zip(gk, gs)]
                sub = [(ctx.realized(k, s, d), s) for k, s in zip(rk, rs)]
                p, _ = ctx.points_delta(ctx.final, team, add=add, sub=sub)
                row["realized_pts_delta"] = -p
            fd, table = ctx.fc_at(d)
            if table is not None and team in table:
                add = [(ctx.est_ros(k, s, d), s) for k, s in zip(rk, rs)]
                sub = [(ctx.est_ros(k, s, d), s) for k, s in zip(gk, gs)]
                p, _ = ctx.points_delta(table, team, add=add, sub=sub)
                row["proj_marginal_pts"] = p
            rows.append(row)
    return pd.DataFrame(rows)


def corr_table(df: pd.DataFrame, target: str, preds: list[str], label: str) -> pd.DataFrame:
    out = []
    for p in preds:
        sub = df[[p, target]].dropna()
        if len(sub) < 8:
            continue
        rho, pv = spearmanr(sub[p], sub[target])
        pear = np.corrcoef(sub[p], sub[target])[0, 1]
        mae = float(np.mean(np.abs(sub[p] - sub[target])))
        out.append(dict(sample=label, predictor=p, n=len(sub), spearman=round(rho, 3), p_value=round(pv, 4),
                        pearson=round(pear, 3), mae_sgp=round(mae, 2)))
    return pd.DataFrame(out)


def sign_accuracy(df: pd.DataFrame, preds: list[str], target: str = "realized_delta", deadzone: float = 0.25) -> pd.DataFrame:
    """Share of swaps where the predictor's sign matches the realized sign.
    Realized deltas inside +/- deadzone SGP are treated as coin flips and
    excluded (a wash cannot be called right or wrong)."""
    sub = df[df[target].abs() >= deadzone]
    out = []
    for p in preds:
        s2 = sub[[p, target]].dropna()
        s2 = s2[s2[p] != 0]
        if s2.empty:
            continue
        hit = (np.sign(s2[p]) == np.sign(s2[target])).mean()
        out.append(dict(predictor=p, n=len(s2), sign_hit_rate=round(float(hit), 3)))
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------
# Q3: marginal vs raw
# ---------------------------------------------------------------------------
def marginal_vs_raw(scored: pd.DataFrame, trades: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    m = scored.dropna(subset=["proj_marginal_pts"]).copy()
    m = m[["date", "team", "kind", "player_in", "player_out", "est_ros_delta", "proj_marginal_pts",
           "realized_delta", "realized_pts_delta"]]
    t = trades.dropna(subset=["proj_marginal_pts"]).copy()
    t = t.rename(columns={"received": "player_in", "gave": "player_out"})
    t["kind"] = "trade"
    m = pd.concat([m, t[m.columns.intersection(t.columns)]], ignore_index=True)
    m["raw_band"] = m.est_ros_delta.apply(band)
    m["marg_band"] = m.proj_marginal_pts.apply(band)
    m["real_band"] = m.realized_pts_delta.apply(band)
    m["disagree"] = m.raw_band != m.marg_band
    m["raw_right"] = m.raw_band == m.real_band
    m["marg_right"] = m.marg_band == m.real_band
    m["raw_abs_err"] = (m.est_ros_delta - m.realized_pts_delta).abs()
    m["marg_abs_err"] = (m.proj_marginal_pts - m.realized_pts_delta).abs()
    summ = []
    for lab, g in (("all moves", m), ("disagreements", m[m.disagree]), ("agreements", m[~m.disagree]),
                   ("Trade Winds only", m[m.team == dl.MY_TEAM])):
        if g.empty:
            continue
        summ.append(dict(sample=lab, n=len(g), raw_band_matches_realized=round(g.raw_right.mean(), 3),
                         marginal_band_matches_realized=round(g.marg_right.mean(), 3),
                         raw_mae_pts=round(g.raw_abs_err.mean(), 2), marginal_mae_pts=round(g.marg_abs_err.mean(), 2),
                         raw_spearman=round(spearmanr(g.est_ros_delta, g.realized_pts_delta)[0], 3) if len(g) > 5 else np.nan,
                         marginal_spearman=round(spearmanr(g.proj_marginal_pts, g.realized_pts_delta)[0], 3) if len(g) > 5 else np.nan))
    return m, pd.DataFrame(summ)


# ---------------------------------------------------------------------------
# Q4: closers and saves
# ---------------------------------------------------------------------------
def parse_draft_rosters() -> dict:
    from bs4 import BeautifulSoup
    p = dl.ME_DIR / "audit" / "2026" / "raw" / "cbs_draft_results_2026.html"
    s = BeautifulSoup(open(p).read(), "html.parser")
    out, team = {}, None
    for r in s.find("table").find_all("tr"):
        cls = r.get("class") or []
        cells = [c.get_text(" ", strip=True) for c in r.find_all(["td", "th"])]
        if "subtitle" in cls:
            team = cells[0]
            out[team] = []
        elif team and cells and cells[0] and "label" not in cls:
            txt = cells[0]
            name, _, rest = txt.partition(" • ")
            parts = name.rsplit(" ", 1)
            nm, pos = (parts[0], parts[1]) if len(parts) == 2 else (name, "")
            out[team].append(dict(player=nm, pos=pos, key=dl.ckey(nm), side=dl.side_of(pos)))
    return out


def draft_rosters_reverse(ctx: Ctx) -> dict:
    """Opening-day rosters rebuilt by undoing the 2026 log from the final
    (Sep 21) CBS rosters. The CBS draft-results HTML only parses cleanly for
    9 of 12 teams (three teams' rows are merged into neighbours), so it is
    used as a check, not the source."""
    fin = json.load(open(dl.DATA / "rosters" / "rosters_2026.json"))
    ros = {t: {(dl.ckey(p["player_name"]), dl.side_of(p.get("position", ""))) for p in pl} for t, pl in fin.items()}
    partner = {}
    for tr in ctx.trades:
        if tr["team_b"]:
            partner[(tr["date"], tr["team_a"])] = tr["team_b"]
            partner[(tr["date"], tr["team_b"])] = tr["team_a"]
    for r in ctx.tx.sort_values("dt", ascending=False).itertuples():
        kk = (r.key, r.side)
        ros.setdefault(r.team, set())
        if r.action == "Add":
            ros[r.team].discard(kk)
        elif r.action == "Drop":
            ros[r.team].add(kk)
        elif r.action == "Trade":
            ros[r.team].discard(kk)
            o = partner.get((r.date, r.team))
            if o:
                ros.setdefault(o, set()).add(kk)
    return {t: [dict(key=k, side=s) for k, s in v] for t, v in ros.items()}


def roster_intervals(ctx: Ctx, draft: dict) -> pd.DataFrame:
    """(team, key, side, start, end) ownership intervals from draft + log."""
    owner = {}
    iv = []
    for team, plist in draft.items():
        for p in plist:
            owner[(p["key"], p["side"])] = (team, dl.SEASON_START)
    for r in ctx.tx.sort_values("dt").itertuples():
        kk = (r.key, r.side)
        if r.action in ("Add", "Trade"):
            if kk in owner and owner[kk][0] != r.team:
                t0, s0 = owner[kk]
                iv.append((t0, r.key, r.side, s0, r.date))
            if kk not in owner or owner[kk][0] != r.team:
                owner[kk] = (r.team, r.date)
        elif r.action == "Drop":
            if kk in owner and owner[kk][0] == r.team:
                t0, s0 = owner.pop(kk)
                iv.append((t0, r.key, r.side, s0, r.date))
    for (k, s), (t0, s0) in owner.items():
        iv.append((t0, k, s, s0, date(2026, 10, 1)))
    return pd.DataFrame(iv, columns=["team", "key", "side", "start", "end"])


def saves_analysis(ctx: Ctx) -> dict:
    res = {}
    pit = pd.read_csv(dl.DATA / "actuals" / "pitching_2026.csv", usecols=["Name", "xMLBAMID", "SV", "Team"])
    savers = pit[pit.SV > 0].copy()
    savers["key"] = savers.Name.apply(dl.key)
    pre = ctx.pre["pitching"]
    savers["pre_sv"] = savers.key.apply(lambda k: (pre.get(k) or {}).get("sv", 0) or 0)
    savers["pre_closer"] = savers.pre_sv >= 15
    mlb = dict(total_saves=int(savers.SV.sum()),
               share_by_preseason_closers=round(savers[savers.pre_closer].SV.sum() / savers.SV.sum(), 3),
               n_preseason_closers=int((ctx_pre_closers := [k for k, v in pre.items() if (v.get("sv") or 0) >= 15]).__len__()),
               n_pitchers_with_save=int(len(savers)))
    res["mlb"] = mlb

    # Fantasy team save sources
    draft = draft_rosters_reverse(ctx)
    html = parse_draft_rosters()
    chk = []
    for t, pl in html.items():
        if len(pl) == 23 or (t == "Legacy" and len(pl) == 22):
            a = {(p["key"], p["side"]) for p in pl}
            b = {(p["key"], p["side"]) for p in draft.get(t, [])}
            chk.append(dict(team=t, html_players=len(a), rebuilt_players=len(b), overlap=len(a & b)))
    res["draft_check"] = pd.DataFrame(chk)
    iv = roster_intervals(ctx, draft)
    iv = iv[iv.side == "pitching"]
    rows = []
    for r in iv.itertuples():
        pid = ctx.ids.get(r.key)
        if pid is None:
            continue
        gl = ctx.gl(r.key, "pitching")
        if gl.empty:
            continue
        g = gl[(gl.date >= r.start) & (gl.date < r.end)]
        sv = int(g.sv.sum())
        if sv:
            pre_sv = (pre.get(r.key) or {}).get("sv", 0) or 0
            rows.append(dict(team=r.team, pitcher=r.key, start=r.start, end=r.end, saves=sv,
                             pre_sv=pre_sv, pre_closer=pre_sv >= 15,
                             drafted=(r.start == dl.SEASON_START)))
    ts = pd.DataFrame(rows)
    final_sv = {t: c.get("sv") for t, c in ctx.final.items()}
    team_tab = []
    for t, g in ts.groupby("team"):
        tot = g.saves.sum()
        team_tab.append(dict(team=t, saves_attributed=int(tot), cbs_final_sv=final_sv.get(t),
                             from_preseason_closers=int(g[g.pre_closer].saves.sum()),
                             from_non_closers=int(g[~g.pre_closer].saves.sum()),
                             pct_non_closers=round(g[~g.pre_closer].saves.sum() / tot, 3) if tot else np.nan,
                             from_drafted=int(g[g.drafted].saves.sum()),
                             from_in_season_pickups=int(g[~g.drafted].saves.sum())))
    res["team_saves"] = pd.DataFrame(team_tab).sort_values("cbs_final_sv", ascending=False)
    res["team_save_detail"] = ts

    # Depth chart accuracy (07-03 snapshot; no earlier or later versions exist)
    dc = json.loads(dl._git_show(dl.DEPTH_CHART_COMMITS[date(2026, 7, 3)], "move_evaluator/data/closer_monkey/depth_chart.json"))
    snap = date(2026, 7, 4)
    # team id per listed pitcher, from their game log
    allsv = {}
    for r in savers.itertuples():
        gl = dl.fetch_gamelog(int(r.xMLBAMID), "pitching")
        if gl.empty:
            continue
        g = gl[gl.date >= snap]
        for tid, gg in g.groupby("team"):
            allsv.setdefault(tid, {})
            allsv[tid][r.key] = allsv[tid].get(r.key, 0) + int(gg.sv.sum())

    def team_id_of(name):
        k = dl.ckey(name)
        pid = ctx.ids.get(k)
        if pid is None:
            return None
        gl = dl.fetch_gamelog(pid, "pitching")
        if gl.empty or "team" not in gl:
            return None
        g = gl[gl.date < snap]
        g = g if not g.empty else gl
        return g.team.mode().iloc[0]

    drows = []
    for e in dc["depth_chart"]:
        tid = None
        for role in ("closer", "first_in_line", "second_in_line"):
            if e.get(role):
                tid = team_id_of(e[role])
                if tid is not None:
                    break
        tsv = allsv.get(tid, {})
        total = sum(tsv.values())
        top = max(tsv, key=tsv.get) if tsv else None
        cl, f1, f2 = (dl.ckey(e.get("closer") or ""), dl.ckey(e.get("first_in_line") or ""),
                      dl.ckey(e.get("second_in_line") or ""))
        drows.append(dict(mlb_team=e["team"], committee=e.get("committee"), listed_closer=e.get("closer"),
                          first_in_line=e.get("first_in_line"), team_sv_after=total,
                          closer_sv_after=tsv.get(cl, 0), first_sv_after=tsv.get(f1, 0), second_sv_after=tsv.get(f2, 0),
                          closer_share=round(tsv.get(cl, 0) / total, 3) if total else np.nan,
                          listed_closer_led=(top == cl), top_saver_after=top, top_saver_sv=tsv.get(top, 0) if top else 0,
                          top_saver_listed=top in (cl, f1, f2)))
    res["depth_chart"] = pd.DataFrame(drows)
    return res


# ---------------------------------------------------------------------------
# IL panel: out-of-sample check on 2026
# ---------------------------------------------------------------------------
def il_panel_oos() -> dict:
    """Score the shipped IL model (trained 2023-2025) on the 2026 season it
    never saw. Uses the cached il_2026 / players_2026 files only."""
    import il_panel as ip
    from sklearn.metrics import roc_auc_score
    art = json.load(open(dl.DATA / "il_history" / "il_event_model.json"))
    panel = ip.build_panel(train_years=[2026])
    X = ip._design(panel)
    z = art["intercept"] + X @ np.array(art["coef"])
    p = 1 / (1 + np.exp(-z))
    y = panel["event"].to_numpy()
    dec = pd.qcut(p, 5, labels=False, duplicates="drop")
    cal = pd.DataFrame({"quintile": dec, "pred": p, "obs": y}).groupby("quintile").agg(
        n=("obs", "size"), mean_pred=("pred", "mean"), obs_rate=("obs", "mean")).reset_index()
    base = float(y.mean())
    brier = float(np.mean((p - y) ** 2))
    brier_base = float(np.mean((base - y) ** 2))
    return dict(summary=pd.DataFrame([dict(players=len(y), auc_2026=round(roc_auc_score(y, p), 3),
                                           auc_cv_2023_2025=art["cv"]["auc_pooled"],
                                           obs_il_rate=round(base, 3), mean_pred=round(float(p.mean()), 3),
                                           brier=round(brier, 4), brier_base_rate_only=round(brier_base, 4))]),
                calibration=cal)
