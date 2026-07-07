# AYRL 2026 Bylaws Reference

Extracted from "2026 AYRL Clean Bylaws.pdf" for tool reference.
This file is the authoritative per-season configuration source for the Move Evaluator and AYRL Tool.

---

## League Structure (Section 4)

- **12 AYRL teams** for the 2026 season
- Number of teams varies year to year (people join/leave; confirmed 13 in 2024)

### Eligible MLB Teams (2026)

22 MLB franchises are eligible. Players on these teams may be drafted, auctioned, or picked up.

| Fangraphs Abbrev | Team |
|---|---|
| HOU | Astros |
| ATH | Athletics |
| TOR | Blue Jays |
| ATL | Braves |
| MIL | Brewers |
| CHC | Cubs |
| ARI | Diamondbacks |
| LAD | Dodgers |
| SFG | Giants |
| SEA | Mariners |
| NYM | Mets |
| BAL | Orioles |
| SDP | Padres |
| PHI | Phillies |
| PIT | Pirates |
| TBR | Rays |
| CIN | Reds |
| BOS | Red Sox |
| KCR | Royals |
| DET | Tigers |
| MIN | Twins |
| NYY | Yankees |

### Excluded MLB Teams (2026)

Players on these 8 teams are **ineligible** and must not be included in the replacement-level pool.

| Fangraphs Abbrev | Team |
|---|---|
| LAA | Angels |
| STL | Cardinals |
| CLE | Guardians |
| COL | Rockies |
| WSN | Nationals |
| MIA | Marlins |
| CHW | White Sox |
| TEX | Rangers |

> Note: The excluded team list changes year to year. Update `league_config.py` when bylaws change.

---

## Roster Structure (Section 6)

**23-player roster per team:**

| Slots | Position |
|---|---|
| 1 | C |
| 1 | 1B |
| 1 | 2B |
| 1 | 3B |
| 1 | SS |
| 1 | CI (1B/3B) |
| 1 | MI (2B/SS) |
| 5 | OF |
| 2 | DH (any hitter) |
| 9 | P (any pitcher) |
| **23** | **Total** |

- **14 hitter slots**, **9 pitcher slots**
- Players can only occupy positions for which they are CBS-eligible
- IL slots available per CBS rules (players on IL still count toward roster)

---

## Scoring Categories (Section 8) -- 5x5 Rotisserie

### Batting (5 categories)
1. **AVG** (Batting Average)
2. **HR** (Home Runs)
3. **RBI**
4. **R** (Runs)
5. **SB** (Stolen Bases)

### Pitching (5 categories)
1. **ERA**
2. **WHIP**
3. **W** (Wins)
4. **K** (Strikeouts)
5. **SV** (Saves)

### Qualifying Minimums

- **ERA and WHIP**: minimum **900 IP** across all teams in the league for category points to be awarded (the "Midgets' Rule" -- if the league does not collectively reach 900 IP, ERA/WHIP points are not counted that week/final standings)
- **AVG**: minimum **4,200 AB** across all teams for category points to be awarded (the "REHAB Rule")

> Tool implication: individual team stats below these thresholds should not be penalized; the threshold is league-wide.

---

## FAAB / Waiver Rules (Section 18)

- Each team starts with **100 units** per season
- **Minimum bid: $1** (no $0 FAAB claims for players with auction value)
- FAAB window closes: **Monday 2:00am** (weekly cutoff)
- Units are spent; no rollover between seasons
- Budget split convention (tool default): 67% batting / 33% pitching

---

## Transaction Fees

| Transaction | Fee |
|---|---|
| Add (FAAB auction win) | Units bid |
| Drop | $25 before Sept 1; $10 on/after Sept 1 |
| IL (move to IR) | $5 |
| IL Pickup (ILPU -- signed directly to IL) | $5 (0 units bid) |
| Activated (from IL) | $0 |
| Trade | $5 per player (charged to team trading away the most players; ties split) |

---

## Trades (General Rule 12)

Verbatim from the PDF (General Rule 12, OCR of the scanned bylaws):

> "Trading of players and units (see Section 18) is permissible from Draft Day
> until midnight on August 31st, at a cost of $5 per player per AYRL team."

- **Trade deadline: midnight, August 31** (no trades on/after September 1)
- **No veto / no review**: "trades should be fair and justifiable, although trades are not subject to review"
- **Effective date**: "All trades are effective on the date posted on the CBSSports.com website" (or the next day if a traded player's MLB game had already started)
- **Uneven trades allowed**: a team "may trade less players than it receives or trade units without any player, provided such AYRL team still has the appropriate players to fill all positions at the end of the trade (e.g., by making 'internal moves')"
- **No size limit**: "There is no limit on the number of players or units that may be traded in any one transaction"
- **Traded units lag**: "units acquired in a trade may not be used to acquire a player until the Monday following the reporting of the trade"

---

## Draft (Section 7)

- **Revolving auction draft** (not snake; not salary cap draft)
- **$1 minimum bid** per player
- Draft order and timing set by commissioner before the season

---

## Prizes (Section 9)

Prize structure based on final standings; commissioner (Kenneth / Trade Winds) holds deposits.
Specific amounts set each year; see commissioner for current prize pool.

---

## Key Notes for Move Evaluator

1. **Eligible team filter**: Only project value for players on the 22 eligible teams when computing replacement-level unit values. Already-rostered players from ineligible teams (e.g., waiver additions before a team was excluded mid-season) are handled by individual lookup only.

2. **N_TEAMS**: Use `league_config.get_league_config(year).n_teams` -- do not hardcode.

3. **Qualifying rules**: The 900 IP and 4,200 AB minimums are league-wide, not per-team. They do not affect individual SGP calculations but explain why ERA/WHIP/AVG can occasionally be voided in standings.

4. **100 units**: Confirmed starting budget per team per year. Consistent across years unless bylaws change.

5. **Fangraphs abbreviations**: Use `WSN` (not WSH/WAS), `CHW` (not CWS), `ATH` (not OAK) for Athletics post-relocation.

---

*Last updated: 2026-03-08. Source: "2026 AYRL Clean Bylaws.pdf".*
