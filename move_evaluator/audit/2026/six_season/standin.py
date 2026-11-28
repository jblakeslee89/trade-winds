"""
standin.py: a stand-in preseason projection for seasons with no saved
Fangraphs files.

This is NOT the tool's projection. The Fangraphs files the tool reads
(ATC, Steamer, ZiPS, Steamer rest-of-season) were never saved for 2021 to
2025, so the backtest needs something with the same job: a forecast made
before the season from information available then. This one follows Tom
Tango's Marcel recipe:

  * the player's prior three seasons, weighted 5 / 4 / 3 (most recent first);
  * regressed to the league mean by adding league-average performance worth
    1,200 weighted PA for hitters (100 PA per unit of weight) or 600 weighted
    IP for pitchers (50 IP per unit of weight);
  * an age adjustment on rates: +0.6% per year under 29, -0.3% per year over;
  * playing time: half of last season plus a tenth of the season before,
    plus 200 PA (hitters), 60 IP (starters) or 25 IP (relievers).

Pitchers are regressed to the mean of their own role (starter or reliever,
by share of games started), so that wins and saves per inning are sensible.
A player with no big-league history gets the league mean: 200 PA of an
average hitter, or 40 IP of an average pitcher (60 or 25 if CBS tagged him
SP or RP). The 60-game 2020 season is scaled to 162 games for playing time
only.

It knows nothing a projection system learns in spring: depth charts, role
changes, injuries, minor-league performance. It is static: the same line is
prorated to the days left for every date in the season.
"""
from __future__ import annotations

import numpy as np

import data_layer as dl

WEIGHTS = (5.0, 4.0, 3.0)
BAT_REG_PA = 1200.0
PIT_REG_OUTS = 600.0 * 3
BAT_RATE = ("ab", "h", "hr", "r", "rbi", "sb")
PIT_RATE = ("er", "h", "bb", "k", "w", "sv")


def age_factor(age: float | None) -> float:
    if age is None:
        return 1.0
    f = 1.0 + (29.0 - age) * (0.006 if age < 29 else 0.003)
    return float(np.clip(f, 0.85, 1.12))


class StandIn:
    def __init__(self, directory: dl.Directory):
        self.dir = directory
        self.tot = {(y, g): dl.season_totals(y, g) for y in dl.STAT_YEARS for g in ("hitting", "pitching")}
        self.lg_bat, self.lg_pit = {}, {}
        for y in dl.STAT_YEARS:
            pa = {x: 0.0 for x in BAT_RATE}
            n = 0.0
            for st in self.tot[(y, "hitting")].values():
                if st.get("pos") == "P":          # pitchers batting (NL before 2022)
                    continue
                n += st["pa"]
                for x in BAT_RATE:
                    pa[x] += st[x]
            self.lg_bat[y] = {x: pa[x] / n for x in BAT_RATE}
            roles = {r: [0.0, {x: 0.0 for x in PIT_RATE}] for r in ("SP", "RP", "ALL")}
            for st in self.tot[(y, "pitching")].values():
                if not st["outs"]:
                    continue
                r = "SP" if st["g"] and st["gs"] / st["g"] >= 0.5 else "RP"
                for rr in (r, "ALL"):
                    roles[rr][0] += st["outs"]
                    for x in PIT_RATE:
                        roles[rr][1][x] += st[x]
            self.lg_pit[y] = {r: {x: v[1][x] / v[0] for x in PIT_RATE} for r, v in roles.items()}
        self._cache: dict = {}

    # -- hitters -----------------------------------------------------------
    def batting(self, pid: int | None, year: int) -> dict:
        ck = ("b", pid, year)
        if ck in self._cache:
            return self._cache[ck]
        num = {x: 0.0 for x in BAT_RATE}
        lgn = {x: 0.0 for x in BAT_RATE}
        den = 0.0
        pa_prev = []
        for w, y in zip(WEIGHTS, (year - 1, year - 2, year - 3)):
            st = self.tot[(y, "hitting")].get(pid) if pid else None
            pa = float(st["pa"]) if st else 0.0
            pa_prev.append(pa * 162.0 / dl.SEASON_GAMES[y])
            if pa > 0:
                den += w * pa
                for x in BAT_RATE:
                    num[x] += w * st[x]
                    lgn[x] += w * pa * self.lg_bat[y][x]
        lg = {x: (lgn[x] / den if den else self.lg_bat[year - 1][x]) for x in BAT_RATE}
        rate = {x: (num[x] + BAT_REG_PA * lg[x]) / (den + BAT_REG_PA) for x in BAT_RATE}
        f = age_factor(self.dir.age(pid, year) if pid else None)
        for x in ("h", "hr", "r", "rbi", "sb"):
            rate[x] *= f
        pa = min(700.0, 0.5 * pa_prev[0] + 0.1 * pa_prev[1] + 200.0)
        line = {x: rate[x] * pa for x in BAT_RATE}
        line["pa"] = pa
        line["avg"] = line["h"] / line["ab"]
        line["history_pa"] = den / sum(WEIGHTS)       # weighted PA per unit of weight (for reporting)
        self._cache[ck] = line
        return line

    # -- pitchers ----------------------------------------------------------
    def pitching(self, pid: int | None, year: int, tag: str = "P") -> dict:
        ck = ("p", pid, year, tag if not pid else "")
        if ck in self._cache:
            return self._cache[ck]
        hist = []
        for w, y in zip(WEIGHTS, (year - 1, year - 2, year - 3)):
            st = self.tot[(y, "pitching")].get(pid) if pid else None
            hist.append((w, y, st if st and st["outs"] > 0 else None))
        wg = sum(w * st["g"] for w, _, st in hist if st)
        wgs = sum(w * st["gs"] for w, _, st in hist if st)
        if wg > 0:
            role = "SP" if wgs / wg >= 0.5 else "RP"
        else:
            tags = {t.strip() for t in str(tag).split(",")}
            role = "SP" if tags == {"SP"} else ("RP" if tags == {"RP"} else "ALL")
        num = {x: 0.0 for x in PIT_RATE}
        lgn = {x: 0.0 for x in PIT_RATE}
        den = 0.0
        ip_prev = []
        for w, y, st in hist:
            outs = float(st["outs"]) if st else 0.0
            ip_prev.append(outs / 3.0 * 162.0 / dl.SEASON_GAMES[y])
            if outs > 0:
                den += w * outs
                for x in PIT_RATE:
                    num[x] += w * st[x]
                    lgn[x] += w * outs * self.lg_pit[y][role][x]
        lg = {x: (lgn[x] / den if den else self.lg_pit[year - 1][role][x]) for x in PIT_RATE}
        rate = {x: (num[x] + PIT_REG_OUTS * lg[x]) / (den + PIT_REG_OUTS) for x in PIT_RATE}
        f = age_factor(self.dir.age(pid, year) if pid else None)
        rate["k"] *= f
        for x in ("er", "h", "bb"):
            rate[x] /= f
        base_ip = {"SP": 60.0, "RP": 25.0, "ALL": 40.0}[role]
        ip = min(220.0, 0.5 * ip_prev[0] + 0.1 * ip_prev[1] + base_ip)
        outs = ip * 3.0
        line = {x: rate[x] * outs for x in PIT_RATE}
        line["ip"] = ip
        line["era"] = 9.0 * line["er"] / ip
        line["whip"] = (line["h"] + line["bb"]) / ip
        line["role"] = role
        self._cache[ck] = line
        return line

    def line(self, pid: int | None, side: str, year: int, tag: str = "P") -> dict:
        return self.batting(pid, year) if side == "batting" else self.pitching(pid, year, tag)

    def has_history(self, pid: int | None, side: str, year: int) -> bool:
        g, v = ("hitting", "pa") if side == "batting" else ("pitching", "outs")
        return bool(pid) and any((self.tot[(y, g)].get(pid) or {}).get(v, 0) > 0
                                 for y in (year - 1, year - 2, year - 3))
