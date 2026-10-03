"""Reconstruct fantasy rosters as of any 2026 date.

Rosters are gitignored, so no historical roster file exists. We start from the
final CBS roster scrape and undo every transaction dated after the target date
(Add -> remove, Drop -> restore, Trade -> send back). The draft-day result is
validated against the CBS draft-results page.
"""
from __future__ import annotations

import collections
import json
import re
import unicodedata
from datetime import datetime

from common import AUDIT_DIR, ME_DIR

DRAFT_HTML = AUDIT_DIR.parent / "raw" / "cbs_draft_results_2026.html"


def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\s*\(.*?\)\s*$", "", s)
    s = re.sub(r"[.\']", "", s)
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return " ".join(s.split())


def load_final_rosters() -> dict[str, list[dict]]:
    return json.loads((ME_DIR / "data/rosters/rosters_2026.json").read_text())


def load_transactions() -> list[dict]:
    return json.loads((ME_DIR / "data/league_history/transactions_2026.json").read_text())


def orphan_moves() -> list[dict]:
    """Players who changed teams with no transaction of their own: CBS records
    only one side of some trades. Each orphan is dated to a recorded trade
    between the same two teams (the latest one; for Kyle Tucker this matches
    the 4 July snapshot, which still had him on Trade Winds)."""
    html = parse_draft_html()
    dteam = {norm(p["player_name"]): t for t, ps in html.items() for p in ps}
    fteam = {norm(p["player_name"]): (t, p) for t, ps in load_final_rosters().items() for p in ps}
    txs = load_transactions()
    seen = {norm(p["player_name"]) for t in txs for p in t["players"]}
    trades = [(t["date_dt"], t["team"], p.get("traded_from")) for t in txs
              for p in t["players"] if p["action_type"] == "Trade"]
    out = []
    for n, dt in dteam.items():
        if n in seen or n not in fteam or fteam[n][0] == dt:
            continue
        ft, pdict = fteam[n]
        # Date the move to the latest recorded trade between the two teams
        # (CBS logged the other players in that deal but not this one).
        cands = sorted({d for d, to, frm in trades if {to, frm} == {dt, ft}})
        if cands:
            out.append({"key": n, "from": dt, "to": ft, "date_dt": cands[-1], "player": pdict})
    return out


def rosters_asof(cutoff: datetime, fix_orphans: bool = True) -> dict[str, dict[str, dict]]:
    """{team: {norm_name: player_dict}} as of `cutoff` (transactions strictly
    after the cutoff are undone)."""
    final = load_final_rosters()
    ros = {t: {norm(p["player_name"]): dict(p) for p in ps} for t, ps in final.items()}
    txs = sorted(load_transactions(), key=lambda t: t["date_dt"], reverse=True)
    if fix_orphans:
        for o in orphan_moves():
            if datetime.fromisoformat(o["date_dt"]) > cutoff:
                ros[o["to"]].pop(o["key"], None)
                ros[o["from"]][o["key"]] = dict(o["player"])
    for tx in txs:
        if datetime.fromisoformat(tx["date_dt"]) <= cutoff:
            break
        team = tx["team"]
        for p in tx["players"]:
            k = norm(p["player_name"])
            pd_ = {"player_name": p["player_name"], "position": p.get("position"),
                   "mlb_team": p.get("mlb_team")}
            a = p["action_type"]
            if a == "Add":
                ros.setdefault(team, {}).pop(k, None)
            elif a == "Drop":
                ros.setdefault(team, {})[k] = pd_
            elif a == "Trade":
                ros.setdefault(team, {}).pop(k, None)
                src = p.get("traded_from")
                if src:
                    ros.setdefault(src, {})[k] = pd_
    return ros


def parse_draft_html() -> dict[str, list[dict]]:
    """Parse the CBS draft-results page. The saved page is misordered after the
    OGs block (two teams' picks run together under one header and three
    headers are empty), so each block is split into 23-pick chunks and every
    chunk is assigned to the team that owns most of those players by the
    first transaction or the final roster. Returns {team: [player dicts]}."""
    from bs4 import BeautifulSoup
    s = BeautifulSoup(DRAFT_HTML.read_text(encoding="latin-1"), "html.parser")
    blocks, cur = [], None
    for r in s.find("table").find_all("tr"):
        cl = r.get("class") or []
        tx = [c.get_text(" ", strip=True) for c in r.find_all(["td", "th"])]
        if "subtitle" in cl:
            cur = [tx[0], []]
            blocks.append(cur)
            continue
        if "label" in cl or not tx or not tx[0]:
            continue
        cur[1].append(tx[0])

    def split(entry: str) -> dict:
        left, _, mlb = entry.partition("•")
        left = left.strip()
        name, _, pos = left.rpartition(" ")
        return {"player_name": name.strip(), "position": pos.strip(), "mlb_team": mlb.strip()}

    # ownership evidence
    final = load_final_rosters()
    owner = {norm(p["player_name"]): t for t, ps in final.items() for p in ps}
    first = {}
    for tx in sorted(load_transactions(), key=lambda t: t["date_dt"]):
        for p in tx["players"]:
            k = norm(p["player_name"])
            if k not in first:
                # first event: a Drop/Trade-away/IL means the drafter held him
                if p["action_type"] == "Trade":
                    first[k] = p.get("traded_from")
                elif p["action_type"] != "Add":
                    first[k] = tx["team"]
    out: dict[str, list[dict]] = {}
    for team, entries in blocks:
        players = [split(e) for e in entries]
        for k in range(0, len(players), 23):
            chunk = players[k:k + 23]
            votes = collections.Counter()
            for p in chunk:
                n = norm(p["player_name"])
                if first.get(n):
                    votes[first[n]] += 2
                if owner.get(n):
                    votes[owner[n]] += 1
            assigned = votes.most_common(1)[0][0] if votes else team
            out.setdefault(assigned, []).extend(chunk)
    return out


def validate_draft_reconstruction() -> tuple[dict, dict[str, list[dict]]]:
    """Compare reverse-transaction draft rosters with the draft page.
    Returns (report, best draft rosters) where the best roster is the HTML
    roster when present, else the reconstruction."""
    html = parse_draft_html()
    recon = rosters_asof(datetime(2026, 3, 29))
    report = {}
    best = {}
    for team in recon:
        r = set(recon[team])
        h = {norm(p["player_name"]) for p in html.get(team, [])}
        report[team] = {"html_n": len(h), "recon_n": len(r),
                        "overlap": len(r & h),
                        "html_only": sorted(h - r)[:8], "recon_only": sorted(r - h)[:8]}
        if len(h) >= 23:
            best[team] = html[team]
        elif len(h) >= 20:
            # page dropped a row: top up from the reconstruction
            best[team] = html[team] + [recon[team][k] for k in sorted(r - h)][:23 - len(h)]
        else:
            best[team] = list(recon[team].values())
    return report, best


if __name__ == "__main__":
    rep, best = validate_draft_reconstruction()
    for t, v in rep.items():
        print(t, v)
    print({t: len(v) for t, v in best.items()})
