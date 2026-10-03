"""Parse the saved CBS 2026 draft results page into draft_2026_rosters.csv.

The page holds one table: a team header row ("subtitle") followed by player
rows of the form "Name POS (bullet) TEAM", CBS positional rank, overall rank.
CBS ranks on this page are end-of-season CBS ranks, not draft order or price.
The MLB team shown is the player's team when the page was saved (Oct 2026).

Data problem found while parsing (documented in FINDINGS.md):
  * The CBS page is mislabeled. Yankees, Big Reds Roids and Stompers show
    empty rosters. The "OGs" block holds 46 players (OGs, then Stompers),
    the "Gems" block 45 (Gems, then Legacy), and the "Legacy" block holds the
    Yankees' draft. Big Reds Roids' draft is absent from the page entirely.
  * Reconciliation: each player's drafting team is inferred from his first
    2026 transaction (IL/Drop/Minors by team X, or a trade away from X) or,
    with no transaction, his final-roster team. Within each CBS block, the
    inferred team wins when it is one of the block's candidate teams;
    otherwise the block's majority team is used.
  * Big Reds Roids (22 of 23) and the Yankees' missing pick (Freddie Freeman)
    are reconstructed from final rosters and transactions only
    (source = "reconstructed"). The 23rd Big Reds pick cannot be identified.
"""
from __future__ import annotations

import collections
import html as htmllib
import json
import re
import unicodedata
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ME = HERE.parents[2]
RAW = HERE.parent / "raw" / "cbs_draft_results_2026.html"
OUT = HERE / "draft_2026_rosters.csv"
ROSTERS = ME / "data" / "rosters" / "rosters_2026.json"
TXNS = ME / "data" / "league_history" / "transactions_2026.json"


def norm(s: str) -> str:
    s = re.sub(r"\s*\((Batter|Pitcher)\)", "", str(s))
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = s.replace(".", "").replace("'", "")
    s = re.sub(r"\s+(jr|sr|ii|iii)$", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


def parse_raw() -> pd.DataFrame:
    h = RAW.read_text(encoding="utf-8", errors="replace")
    start = h.find("<table")
    end = h.find("</table>", start)
    rows = re.split(r"<tr\b", h[start:end])[1:]  # rows are not always closed
    team, out, order = None, [], {}
    for r in rows:
        m = re.search(r'<td colspan="3">([^<]+)</td>', r)
        if m and "playerLink" not in r:
            team = htmllib.unescape(m.group(1)).strip()
            order[team] = 0
            continue
        if "playerLink" not in r:
            continue
        name = htmllib.unescape(re.search(r"class='playerLink'[^>]*>([^<]+)</a>", r).group(1)).strip()
        pt = re.search(r'<span class="playerPositionAndTeam">([^<]+)</span>', r)
        pos, mlb = "", ""
        if pt:
            txt = htmllib.unescape(pt.group(1)).replace("\x95", "|").replace("•", "|")
            parts = [p.strip() for p in txt.split("|")]
            pos = parts[0]
            mlb = parts[1] if len(parts) > 1 else ""
        tds = re.findall(r'<td align="right">([^<]*)</td>', r)
        pid = re.search(r"playerpage/(\d+)", r)
        order[team] += 1
        side = "pitching" if pos in ("P", "SP", "RP") else "batting"
        if "(Pitcher)" in name:
            side = "pitching"
        out.append({
            "cbs_block_label": team, "slot_order": order[team],
            "player_name": re.sub(r"\s*\((Batter|Pitcher)\)", "", name),
            "cbs_name": name, "cbs_position": pos, "mlb_team_oct": mlb, "side": side,
            "cbs_pos_rank": tds[0].strip() if tds else "",
            "cbs_overall_rank": pd.to_numeric(tds[1].strip(), errors="coerce") if len(tds) > 1 else None,
            "cbs_player_id": pid.group(1) if pid else "",
        })
    return pd.DataFrame(out)


def first_transactions() -> dict:
    txns = sorted(json.loads(TXNS.read_text()), key=lambda x: x["date_dt"])
    first = {}
    for x in txns:
        for p in x["players"]:
            k = norm(p["player_name"])
            if k in first:
                continue
            a = p["action_type"]
            tm = p.get("traded_from") if a == "Trade" else x["team"]
            first[k] = (a, tm, x["date_dt"][:10], p.get("position", ""))
    return first


def reconcile(raw: pd.DataFrame) -> pd.DataFrame:
    rosters = json.loads(ROSTERS.read_text())
    final = {norm(p["player_name"]): (t, p) for t, ps in rosters.items() for p in ps}
    first = first_transactions()

    def inferred(k):
        if k in first:
            a, tm, _, _ = first[k]
            return tm if a in ("IL", "Drop", "Trade", "Minors") else None
        return final[k][0] if k in final else None

    raw = raw.copy()
    raw["_k"] = raw["player_name"].map(norm)
    raw["inferred_team"] = raw["_k"].map(inferred)
    # Candidate teams per block = teams inferred for >= 5 of its rows
    cand = {}
    for blk, g in raw.groupby("cbs_block_label"):
        c = collections.Counter(t for t in g["inferred_team"] if t)
        cand[blk] = [t for t, v in c.most_common() if v >= 5] or [blk]
    teams = []
    for _, r in raw.iterrows():
        cs = cand[r["cbs_block_label"]]
        if r["inferred_team"] in cs:
            teams.append(r["inferred_team"])
        elif len(cs) == 1:
            teams.append(cs[0])
        else:  # ambiguous two-team block: take neighbour's team
            teams.append(teams[-1] if teams else cs[0])
    raw["team"] = teams
    raw["source"] = "cbs_page"

    # Reconstruct picks absent from the page
    present = set(raw["_k"])
    extra = []
    counts = raw.groupby("team").size().to_dict()
    for team in rosters:
        if counts.get(team, 0) >= 23:
            continue
        for k in sorted((set(first) | set(final)) - present):
            if k in first:
                a, tm, _, pos = first[k]
                if tm != team or a not in ("IL", "Drop", "Trade", "Minors"):
                    continue
                name = None
            elif final[k][0] == team:
                pos = final[k][1]["position"]
                name = final[k][1]["player_name"]
            else:
                continue
            if name is None:
                name = final[k][1]["player_name"] if k in final else k.title()
            extra.append({
                "cbs_block_label": "", "slot_order": None, "player_name": name,
                "cbs_name": "", "cbs_position": pos, "mlb_team_oct": "",
                "side": "pitching" if pos in ("P", "SP", "RP") else "batting",
                "cbs_pos_rank": "", "cbs_overall_rank": None, "cbs_player_id": "",
                "_k": k, "inferred_team": team, "team": team, "source": "reconstructed",
            })
    df = pd.concat([raw, pd.DataFrame(extra)], ignore_index=True)
    return df.drop(columns=["_k"])


if __name__ == "__main__":
    df = reconcile(parse_raw())
    df.to_csv(OUT, index=False)
    print(df.groupby(["team", "source"]).size().unstack(fill_value=0))
    print(f"wrote {len(df)} rows to {OUT}")
