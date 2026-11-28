# Six-Season Backtest: Swap Verdict and FAAB Unit Price (2021 to 2026)

November 27, 2026. Analysis only: this backtest changed no model code and committed nothing.

Two versions of the FAAB schedule are scored. The October step schedule (0.15 SGP per unit with 18 or more weeks left, 0.05 with 8 to 18, 0 below 8) is the committed one. On November 27 the working tree replaced it with anchor points joined by straight lines (0.15 at 18 weeks, 0.05 at 13, 0.02 at 4, floor 0.02). `PACE_WEIGHT_MAX` and `PACE_FULL_SAMPLE` are the same in both.

Regenerate every table: `/opt/anaconda3/bin/python3 move_evaluator/audit/2026/six_season/run_all.py` (about 65 seconds with the game logs cached; a first run downloads about 2,000 logs from the MLB Stats API and takes about 90 seconds longer). Output: `tables.md` (every table), `tables/*.csv`, headline numbers in `key_numbers.json`.

Intervals are 90% bootstrap intervals that resample team-seasons, so one manager's season of moves stays together. SGP uses the denominators in `data/league_history/sgp_denominators.json` (the ones `sgp_engine.py` loads).

## Summary

1. The sample is 5.4 times the 2026 one: 781 swaps (transactions with one add and one drop), 2,324 adds, 1,296 paid adds, 7,597 units. Every one was scored. No name went unmatched and no game log failed to download.
2. Projections for these seasons are a stand-in, built from each player's prior three seasons. On 2026 adds it ranked players as well as the tool's own projections (rank correlation 0.44 against 0.38). It is frozen at Opening Day, which the tool's Steamer file is not, so every result below overstates what pace adds to the live tool. See "The stand-in projection".
3. Base rate: the added player beat the dropped player in 56% of swaps (53 to 60). By season: 43, 64, 58, 57, 56, 56. The 61% quoted for 2026 is 56% here, because the denominators were rebuilt in October and three swaps had been scored against a missing or wrong player.
4. The shipped blend gets direction right 55% of the time (51 to 58) with rank correlation 0.12 (0.04 to 0.19). That beats projection only (51%, 0.04). It does not beat "always say the add is better" (56%).
5. More weight on pace did better in this test. At `PACE_WEIGHT_MAX` 1.0: 59% and 0.16. Fitted on five seasons and scored on the sixth, the chosen weight was 1.0 in all six folds. Scored with the tool's own saved 2026 projections, the same swaps give 0.20 at 0.5, 0.27 at 0.75 and 0.26 at 1.0.
6. No rule beats the base rate on direction with any confidence. The best is 58.7% against 56.1%, a difference of 2.6 points (-2.2 to 6.9). A "gain" reading from the shipped blend was right 63% of the time (57 to 68); a "loss" reading was right 50% (44 to 56).
7. The skill sits from June 1 on and with hitters. Pitcher swaps before June 1 (145 of them) show nothing: every rule scores 49 to 50% with a rank correlation at or below zero, against a base rate of 57%. The 2026 pattern, skill in April and May only, did not repeat: the blend's correlation is above zero in 5 of 6 seasons from June on and in 3 of 6 before.
8. `PACE_FULL_SAMPLE`: 100 PA / 30 IP and 50 / 15 tie; longer ramps and no ramp do worse. The 50 PA / 10 IP floor in today's year-to-date file makes no measurable difference to swaps.
9. The redesign floated in the November review (playing time and role from recent usage, rates from the projection) does not hold up. It matches pace for hitter swaps (0.22 against 0.25) and is worse than the projection alone for pitcher swaps (-0.05 against -0.02). On held-out seasons it scores 0.07 against 0.17 for pace.
10. By category, pace helps swaps most in R, ERA and WHIP, helps at half weight in SB, helps saves from June, adds little in RBI, K, W and HR, and hurts AVG. A separate pace weight per category does not improve the verdict: weights fitted on five seasons scored 0.10 on the sixth, below the shipped blend.
11. FAAB: the average unit bought 0.050 SGP above a free pickup (0.025 to 0.080). With 18 or more weeks left: 0.065 (0.025 to 0.114), against 0.15 in both versions of the schedule. In the last eight weeks: 0.026 (0.004 to 0.050), against 0 in the October step and 0.02 in the November anchors.
12. The 0.166 behind the shipped 0.15 reproduces (0.160) only with the audit's free-pickup yardstick. Half of it comes from one yardstick cell: four pitchers picked up free in March 2026.
13. Six seasons cannot pick a shape for the schedule. A flat 0.05, a three-level step, a straight line, a curve and refitted anchors all score the same on held-out seasons, each a little better than the October step. The November anchors score the same as the October step (100.0 against 100.0): they remove the jumps and keep the 0.15. Early minus late is +0.032 per unit (-0.011 to 0.082).
14. Bid size matters more than the calendar. Bids of 1 to 4 units returned 0.140 per unit (0.071 to 0.226); bids of 5 or more returned 0.023 (0.006 to 0.042), in any part of the season. The larger bids bought no more extra production per player than the small ones (0.30 SGP against 0.29). They hold 77% of all units spent.

## Recommended values

| Constant | October (committed) | Working tree, November 27 | Recommended | Confidence |
|---|---|---|---|---|
| `PACE_WEIGHT_MAX` | 0.5 | 0.5 | 0.75 | Medium |
| `PACE_FULL_SAMPLE` | 100 PA / 30 IP | 100 PA / 30 IP | No change | High |
| `LAMBDA_SCHEDULE`, anchor at 18 weeks | 0.15 (step, 18 or more) | 0.15 | 0.065, together with a shrink of the early edge estimate; otherwise no change | High that 0.15 overstates the average; medium on the remedy |
| `LAMBDA_SCHEDULE`, anchor at 13 weeks | 0.05 (step, 8 to 18) | 0.05 | 0.03 | Low; 0.05 is inside the interval |
| `LAMBDA_SCHEDULE`, anchor at 4 weeks | 0 (step, under 8) | 0.02 | No change | Medium |
| `LAMBDA_FLOOR` | none | 0.02 | No change | Medium |
| `SWAP_BASE_RATE` | not in the code | 0.61 | 0.56 | High |
| `SWAP_GAIN_HIT_RATE` | not in the code | 0.72 | 0.63 | Medium |
| `SWAP_NEGATIVE_HIT_RATE` | not in the code | 0.46 | 0.50 | Medium |

In the anchor format: `LAMBDA_SCHEDULE = [(18.0, 0.065), (13.0, 0.03), (4.0, 0.02)]`, `LAMBDA_FLOOR = 0.02`. In the old step format the same evidence gives 0.065 / 0.04 / 0.025 at the 18 and 8 week break points.

**`PACE_WEIGHT_MAX`: 0.75.** Against the shipped 0.5, a weight of 0.75 raises the rank correlation by 0.030 (0.007 to 0.052) and direction by 2.0 points (0.3 to 3.7) on 781 swaps. On direction it is better in all six seasons. On rank correlation it is better in three, level in two (within 0.01) and worse in 2025. The one test with the tool's real projections (144 swaps from 2026) peaks at 0.75. It costs nothing where the same blend ranks single pickups: 0.231 at 0.75 against 0.234 at 0.5, for adds ranked against others made the same day.

I stop short of 1.0, which the fitting chose every time, for two reasons. The stand-in projection never updates, so pace is doing work that Steamer's daily file already does in the live tool. And at 1.0 a regular's projection gets no weight at all, where single-pickup ranking starts to slip (0.225, and 0.189 against 0.213 across all added players). The data rule out going below 0.5: a weight of 0.3 is worse than 0.5 by 0.038 (0.009 to 0.065).

**`PACE_FULL_SAMPLE`: no change.** At the shipped weight of 0.5 the rank correlation is 0.116 with the shipped ramp, 0.117 with half of it (50 PA / 15 IP), 0.085 with double and 0.062 with four times. At 0.75 the first three are 0.146, 0.148 and 0.120. Varying the hitter and pitcher ramps separately changes nothing (0.146 to 0.148 for a hitter ramp of 50 or 100 PA with a pitcher ramp of 15 or 30 IP). Every five-season fold chose 100 / 30.

**`LAMBDA_SCHEDULE`.** Fitted in the anchor format on all six seasons, the values are 0.067 at 18 weeks (0.028 to 0.115), 0.031 at 13 (0.00 to 0.09) and 0.019 at 4 (0.00 to 0.052). Refitted on five seasons and scored on the sixth, anchors of this kind beat the October step in all six seasons. The last anchor and the floor in the working tree (both 0.02) already match. The middle anchor fits best near 0.03; the working tree's 0.05 is within the interval, so that change is optional.

The November anchors remove the jumps the review flagged. They leave the level where it was. Their first anchor is still 0.15, and joining it to 0.05 with a straight line raises the price between 12 and 18 weeks left to 0.099, where units returned 0.059. Unit for unit they price 0.053 too high on average, against 0.040 for the October step. Holding the first anchor at 0.15 and refitting the other two does not rescue it: that version scores no better than the October step.

The first anchor needs care all the same. 0.15 sits above the top of the interval and above every season's figure (highest: 0.103 in 2022). Yet the max bid is the edge divided by this price, so cutting 0.15 to 0.065 on its own would raise every early max bid 2.3 times: a 0.6 SGP edge would price at 9 units where it prices at 4 today. The record argues against bigger early bids. Early bids of 5 or more returned 0.024 per unit and less per player than early bids of 1 to 4 (0.29 SGP against 0.50). Small early bids returned 0.22 per unit (0.11 to 0.36), which is the range 0.15 happens to sit in. So: move the first anchor to 0.065 if the edge is also shrunk before June, as the November review proposed (a 30% edge at 0.065 prices the same 0.6 edge at 2 units). If the edge stays as it is, leave 0.15 alone and describe it as what a unit buys in a small early bid. The working tree shows the max bid as secondary before June, which softens the problem and leaves the number itself 2.3 times larger.

**The three figures quoted beside the verdict.** `SWAP_BASE_RATE`, `SWAP_GAIN_HIT_RATE` and `SWAP_NEGATIVE_HIT_RATE` in the working tree are 0.61, 0.72 and 0.46, from 2026. Six seasons give 0.56 (0.53 to 0.60), 0.63 (0.57 to 0.68) and 0.50 (0.44 to 0.56). The 2026 figures themselves come down to 0.55, 0.66 and 0.49 once the same estimates are scored with the rebuilt denominators and the corrected player matches. The tables are under "Swaps".

## Swaps

All six seasons, 781 swaps (683 moved at least 0.25 SGP and count for direction):

| Rule | Direction right | 90% interval | Rank correlation | 90% interval |
|---|---|---|---|---|
| Projection only (stand-in) | 50.8% | 47.6 to 53.9 | 0.04 | -0.03 to 0.10 |
| Shipped: pace up to 0.5 at 100 PA / 30 IP | 54.8% | 51.2 to 58.0 | 0.12 | 0.04 to 0.19 |
| Pace up to 0.75 | 56.8% | 53.2 to 60.1 | 0.15 | 0.06 to 0.22 |
| Pace up to 1.0 | 58.7% | 55.2 to 61.8 | 0.16 | 0.07 to 0.24 |
| Current pace only, no ramp | 58.6% | 55.1 to 61.6 | 0.14 | 0.05 to 0.22 |
| Always say the add is better | 56.1% | 53.1 to 59.5 | n/a | n/a |

By season (direction right, rank correlation):

| Season | AYRL teams | Swaps | Base rate | Projection only | Shipped blend | Pace up to 1.0 |
|---|---|---|---|---|---|---|
| 2021 | 15 | 96 | 43% | 59%, 0.14 | 61%, 0.28 | 64%, 0.36 |
| 2022 | 15 | 126 | 64% | 48%, 0.07 | 54%, 0.13 | 58%, 0.14 |
| 2023 | 15 | 142 | 58% | 51%, 0.08 | 55%, 0.01 | 60%, 0.01 |
| 2024 | 13 | 153 | 57% | 46%, -0.04 | 54%, 0.12 | 58%, 0.22 |
| 2025 | 13 | 119 | 56% | 54%, 0.18 | 56%, 0.13 | 56%, 0.10 |
| 2026 | 12 | 145 | 56% | 50%, -0.06 | 51%, 0.11 | 58%, 0.22 |

The base rate held between 56% and 64% in five seasons. 2021 is the exception at 43% (36 to 51). Excluding it, the pooled rate is 58% (55 to 62).

By month of the move:

| Month | Swaps | Base rate | Projection only | Shipped blend | Pace up to 1.0 |
|---|---|---|---|---|---|
| March and April | 139 | 57% | 54%, 0.00 | 52%, 0.05 | 54%, 0.08 |
| May | 131 | 58% | 49%, 0.03 | 58%, 0.08 | 59%, 0.17 |
| June | 102 | 51% | 56%, 0.15 | 59%, 0.23 | 63%, 0.19 |
| July | 75 | 58% | 55%, 0.17 | 60%, 0.29 | 70%, 0.28 |
| August | 170 | 61% | 48%, -0.06 | 52%, 0.10 | 58%, 0.18 |
| September | 164 | 49% | 47%, -0.01 | 53%, 0.10 | 54%, 0.15 |

Slices:

| Slice | Swaps | Base rate | Shipped blend | Pace up to 1.0 |
|---|---|---|---|---|
| Before June 1 | 270 | 57% | 55%, 0.06 (-0.06 to 0.17) | 57%, 0.11 (-0.02 to 0.23) |
| June 1 on | 511 | 55% | 55%, 0.17 (0.07 to 0.26) | 60%, 0.22 (0.13 to 0.31) |
| Hitter swaps | 334 | 58% | 59%, 0.21 (0.10 to 0.31) | 61%, 0.25 (0.14 to 0.35) |
| Pitcher swaps | 447 | 55% | 51%, 0.03 (-0.05 to 0.11) | 57%, 0.10 (0.00 to 0.18) |
| Pitchers, before June 1 | 145 | 57% | 50%, -0.09 | 50%, -0.03 |
| Pitchers, June 1 on | 302 | 54% | 52%, 0.13 | 60%, 0.23 (0.12 to 0.33) |
| Trade Winds | 201 | 52% | 57%, 0.17 | 64%, 0.29 (0.04 to 0.46) |
| Every other team | 580 | 58% | 54%, 0.10 | 57%, 0.12 (0.04 to 0.20) |

Trade Winds made 26% of the scored swaps. Pace helps on the other teams' swaps as well, by less.

Weight fitted on five seasons, scored on the sixth: 1.0 with the 100 / 30 ramp in every fold. Held-out direction 58.7% and rank correlation 0.17, against 54.7% and 0.12 for the shipped blend and a 56.1% base rate.

What a reading is worth (shipped blend, swaps of 0.25 SGP or more):

| Reading | Swaps | Right | 90% interval | Base rate for that outcome |
|---|---|---|---|---|
| Gain (estimate of +0.3 or more) | 236 | 63% | 57 to 68 | 56% |
| Loss (estimate of -0.3 or less) | 230 | 50% | 44 to 56 | 44% |

At a pace weight of 1.0 the figures are 65% (61 to 70) and 54% (47 to 61). A loss reading is still a coin flip. Adding a flat lean toward the add, fitted on five seasons, did not lift any rule above the base rate on the sixth.

The same three figures season by season (shipped blend on the stand-in projection; a positive reading is +0.3 SGP or more, a negative one -0.3 or less):

| Season | Swaps of 0.25+ SGP | Base rate | Positive readings | Right | Negative readings | Right |
|---|---|---|---|---|---|---|
| 2021 | 83 | 43% | 33 | 58% | 21 | 71% |
| 2022 | 108 | 64% | 35 | 69% | 29 | 45% |
| 2023 | 132 | 58% | 50 | 60% | 40 | 45% |
| 2024 | 135 | 57% | 40 | 60% | 51 | 55% |
| 2025 | 106 | 56% | 40 | 68% | 39 | 51% |
| 2026 | 119 | 56% | 38 | 66% | 50 | 44% |
| All six | 683 | 56% | 236 | 63% (57 to 68) | 230 | 50% (44 to 56) |

A positive reading beat the base rate in every season, by 2 to 14 points. A negative reading was right more than half the time in three seasons of six.

Where the 2026 figures in the code come from, and what the same swaps give under this backtest's scoring:

| Estimate | Result scored by | Swaps | Base rate | Positive reading right | Negative reading right |
|---|---|---|---|---|---|
| Audit's saved estimates, flat 50/50 blend | The audit (October denominators, its player matches) | 119 | 61% | 72% (of 39) | 46% (of 46) |
| The same estimates | This backtest (rebuilt denominators, corrected matches) | 118 | 55% | 66% (of 35) | 49% (of 47) |
| Tool's projection with this backtest's pace and the shipped ramp | This backtest | 118 | 55% | 69% (of 29) | 51% (of 53) |
| Stand-in projection, shipped blend | This backtest | 118 | 55% | 65% (of 37) | 44% (of 50) |

The first row reproduces the code's figures exactly. The drop from 61% to 55% is scoring, with no change to the estimates.

The bias the 2026 audit found is here too, smaller: dropped players were projected at 2.31 SGP and delivered 1.84; added players were projected at 1.91 and delivered 2.19.

The 2026 check with the tool's own projections (144 swaps; rest-of-season Steamer files saved April 27 and July 3; pace, ramp and results from this backtest):

| Pace weight max | Tool's projection | Stand-in |
|---|---|---|
| 0 | 47%, 0.02 | 50%, -0.07 |
| 0.25 | 47%, 0.10 | 45%, 0.01 |
| 0.5 | 52%, 0.20 | 51%, 0.11 |
| 0.75 | 57%, 0.27 | 53%, 0.17 |
| 1.0 | 58%, 0.26 | 58%, 0.22 |

## Which part of pace helps

"Pace" carries two things: how much a player has played and how well. Splitting them (all 781 swaps, weight max 1.0, gain in rank correlation over projection only):

| What replaces pace in the blend | Rank correlation | Gain over projection only |
|---|---|---|
| Season-to-date pace (shipped) | 0.16 | +0.13 (0.03 to 0.21) |
| Season-to-date rates on projected playing time | 0.14 | +0.10 (0.03 to 0.17) |
| Projection's rates on season-to-date playing time and saves | 0.06 | +0.02 (-0.05 to 0.08) |
| Projection's rates on last-14-day playing time and saves | 0.08 | +0.04 (-0.03 to 0.10) |
| Season-to-date rates on last-14-day playing time and saves | 0.17 | +0.13 (0.03 to 0.22) |

The review's guess was that pace helps through playing time and role, and that its rate information is mostly luck. For swaps the data say the reverse: most of the gain comes from how the two players have performed. Recent playing time helps hitter swaps about as much as pace does (0.22) and hurts pitcher swaps (-0.05), where more innings from a pitcher with poor ratios is a cost. Swapping recent playing time into pace changes nothing (0.17 against 0.16). There is no case here for a redesign.

For ranking a single player the guess holds in several categories. From June on, the last 30 days of playing time predict a player's K (0.33 against 0.22 for the projection), W (0.22 against 0.15), R (0.30 against 0.15) and saves (0.56 against 0.44) better than the projection does.

## Pace by category

Swap level: rank correlation between the estimated and realized difference in that category, pace weight max 1.0 minus projection only (333 hitter swaps, 447 pitcher swaps). Single-player level: the first month from which pace helped in at least nine of ten bootstrap resamples (about 2,000 player-dates per side).

| Category | Gain on swaps | 90% interval | Best weight on swaps | On single players, pace helps from |
|---|---|---|---|---|
| R | +0.14 | 0.06 to 0.22 | 1.0 | April |
| ERA | +0.13 | 0.03 to 0.23 | 1.0 (0.4 before June) | June; it hurts in April |
| WHIP | +0.11 | -0.01 to 0.24 | 0.5 | July; it hurts in April |
| SB | +0.06 (+0.10 at 0.5) | -0.04 to 0.15 | 0.5 to 0.6 | April |
| SV | +0.04 (+0.09 from June) | -0.03 to 0.11 | 1.0 | May |
| RBI | +0.04 | -0.09 to 0.16 | 0.7 | April and May, mixed after |
| K | +0.01 (+0.04 at 0.5) | -0.06 to 0.09 | 0.5 | No steady pattern |
| W | +0.01 | -0.08 to 0.11 | 0.5 | Never; it hurts from May |
| HR | -0.02 | -0.12 to 0.08 | 0 (1.0 from June) | July |
| AVG | -0.15 | -0.28 to -0.01 | 0.1 | Never; it hurts through June |

Only R and ERA gain with an interval clear of zero, and only AVG loses with one. Putting this to work in the verdict fails:

| Design | Direction right | Rank correlation | Chance it beats the shipped blend |
|---|---|---|---|
| Shipped: 0.5 on all ten | 54.8% | 0.12 | n/a |
| 1.0 on all ten | 58.7% | 0.16 | 98% |
| 1.0, none on AVG | 57.1% | 0.14 | 89% |
| 1.0, none on AVG, HR, W, K | 55.2% | 0.11 | 42% |
| Weights per category fitted on the other five seasons | 56.1% | 0.10 | 10% |

One weight for all ten categories does better than any split tried. Recommendation: no per-category weights.

The ERA and WHIP result differs from the 2026 projections audit, which found season-to-date ERA added little before late August. That audit compared against Steamer's rest-of-season file, which already reads this season's strikeouts and walks. The stand-in reads nothing after Opening Day, so treat the ERA and WHIP gains as an upper limit.

## FAAB

Value is the SGP a paid pickup produced while on the roster that bought him, minus what the average free pickup produced per roster-week over the same number of weeks.

| Weeks left | Paid adds | Units | SGP above a free pickup, per unit | 90% interval | October step, same adds | November anchors, same adds |
|---|---|---|---|---|---|---|
| 18 or more | 621 | 3,912 | 0.065 | 0.025 to 0.114 | 0.150 | 0.150 |
| 12 to 18 | 257 | 1,184 | 0.059 | 0.009 to 0.114 | 0.050 | 0.099 |
| 6 to 12 | 241 | 1,786 | 0.018 | -0.007 to 0.044 | 0.023 | 0.035 |
| Under 6 | 177 | 715 | 0.029 | -0.003 to 0.068 | 0.000 | 0.022 |
| All | 1,296 | 7,597 | 0.050 | 0.025 to 0.080 | 0.090 | 0.103 |

By season:

| Season | Teams | Units | Per unit, all | 18 or more weeks left | Under 18 weeks |
|---|---|---|---|---|---|
| 2021 | 15 | 1,142 | -0.010 | -0.025 | 0.003 |
| 2022 | 15 | 1,304 | 0.062 | 0.103 | 0.003 |
| 2023 | 15 | 1,455 | 0.066 | 0.063 | 0.071 |
| 2024 | 13 | 1,224 | 0.067 | 0.077 | 0.057 |
| 2025 | 13 | 1,279 | 0.060 | 0.099 | 0.038 |
| 2026 | 12 | 1,193 | 0.045 | 0.061 | 0.029 |

Units spent in the first three weeks of a season (238 adds, 1,425 units) returned 0.001 per unit (-0.065 to 0.076). The best stretch was 18 to 24 weeks left, mid-April through May: 0.077 and 0.128 in its two three-week bins.

Schedules:

| Schedule | Values (fitted ones on all six seasons) | Held-out squared error (October step = 100) | Seasons better than the October step | Typical miss per unit |
|---|---|---|---|---|
| October step | 0.15 / 0.05 / 0 | 100.0 | n/a | 0.076 |
| November anchors | 0.15 at 18 weeks, 0.05 at 13, 0.02 at 4; floor 0.02 | 100.0 | 4 of 6 | 0.076 |
| Anchors, first kept at 0.15, later two refit | 0.15 / 0.012 / 0.027 | 100.0 | 3 of 6 | 0.075 |
| Anchors, all three refit | 0.067 / 0.031 / 0.019 at 18 / 13 / 4 weeks | 98.8 | 6 of 6 | 0.050 |
| Flat | 0.050 | 98.7 | 5 of 6 | 0.050 |
| Step, levels refit | 0.065 / 0.040 / 0.026 | 98.8 | 5 of 6 | 0.051 |
| Straight line with a floor | 0.031 + 0.0011 x weeks left | 98.8 | 5 of 6 | 0.051 |
| Straight line through zero | 0.0027 x weeks left | 98.8 | 6 of 6 | 0.048 |
| Curve | 0.0195 x weeks left ^ 0.35 | 98.8 | 5 of 6 | 0.050 |
| A unit is worth nothing | 0 | 99.6 | 3 of 6 | 0.069 |

Refit schedules are fitted on five seasons and scored on the sixth; the first two rows are scored as written. "Typical miss" is the gap between realized and scheduled SGP per unit across the 24 season-by-band cells. The October step prices a unit 0.040 too high on average and the November anchors 0.053 too high. Any refit that frees the first value removes that. None of the smooth shapes is distinguishable from flat: the slope of the straight line is 0.0011 per week (-0.0017 to 0.0044), and what one add produces varies so much that no schedule explains more than about 1% of it.

Bid size:

| Bids | Adds | Units | Per unit | 90% interval | Extra SGP per add |
|---|---|---|---|---|---|
| 1 to 4 units | 838 | 1,741 | 0.140 | 0.071 to 0.226 | 0.29 |
| 5 or more | 458 | 5,856 | 0.023 | 0.006 to 0.042 | 0.30 |
| 1 to 4, 18 or more weeks left | 363 | 818 | 0.222 | 0.109 to 0.361 | 0.50 |
| 5 or more, 18 or more weeks left | 258 | 3,094 | 0.024 | -0.005 to 0.056 | 0.29 |
| 1 to 4, under 18 weeks | 475 | 923 | 0.066 | 0.004 to 0.141 | 0.13 |
| 5 or more, under 18 weeks | 200 | 2,762 | 0.022 | 0.007 to 0.039 | 0.31 |

Small bids returned clearly more per unit in five of six seasons; in 2021 both were about zero. Only bids of 20 or more bought clearly better players (1.10 SGP per add on 81 adds), at 35 units each. The "spend early" advice from the 2026 audit survives in one form: small bids early. Larger early bids returned no more than larger late ones.

How much the level depends on the yardstick for "the average free pickup":

| Free-pickup rate measured as | All paid adds | 18 or more weeks left | 2026 only, 18 or more weeks |
|---|---|---|---|
| Month-of-pickup profile pooled over six seasons, scaled to each season (used above) | 0.050 | 0.065 | 0.061 |
| Separate rate per season, side and month, cells of 5 or more pickups | 0.057 | 0.072 | 0.084 |
| The same with no minimum (the 2026 audit's) | 0.067 | 0.078 | 0.160 |
| One rate per season and side | 0.038 | 0.039 | 0.032 |

The audit's yardstick has 82 cells built from 1,028 free pickups; 27 hold fewer than ten. For March 2026 pitchers the cell is four players (Waldrep, Eflin, Schmidt and Blanco, all stashed for the season) at -0.011 SGP per roster-week, against 0.116 for 2026 pitchers overall. The 19 pitchers bought that month were measured against it, and that one cell accounts for the gap between 0.160 and 0.084. Under every yardstick the six-season figure for early units is 0.04 to 0.08.

## What this changes in the earlier write-ups

| Earlier figure | Source | Six seasons |
|---|---|---|
| 61% of swaps come out ahead | 119 swaps, 2026 | 56% (53 to 60) |
| A "gain" reading was right 72% of the time, a "loss" reading 46% | 85 swaps, 2026 | 63% (57 to 68) and 50% (44 to 56) |
| The blend's skill is confined to April and May | 46 and 73 swaps, 2026 | From June on in 5 of 6 seasons; before June in 3 of 6 |
| Pace helps through playing time and role; rates are mostly luck | Untested | Reverse for swaps; true for single players in K, W, R, saves |
| A unit buys 0.17 SGP with 18 or more weeks left | 106 paid adds, 2026 | 0.065 (0.025 to 0.114) |
| Units are worth about zero from August | 2026 | 0.026 in the last eight weeks (0.004 to 0.050) |

Still standing: the blend beats projection only; a loss reading should not be shown as a loss; no verdict rule beats the base rate; large bids return little per unit.

## The stand-in projection

The Fangraphs files the tool reads were never saved for 2021 to 2025. The stand-in (`standin.py`) follows Tom Tango's Marcel recipe: the prior three seasons weighted 5 / 4 / 3, regressed to the league mean (1,200 weighted PA of league-average hitting; 600 weighted IP of league-average pitching for the pitcher's role), an age adjustment on rates, and playing time of half of last season plus a tenth of the one before plus 200 PA (60 IP for starters, 25 for relievers). A player with no big-league history gets the league mean. The same line is prorated to the days left on every date.

How it compares with the real thing, where that can be checked:

- On the 372 adds of 2026 the audit also scored: stand-in against result 0.44, the tool's projection against result 0.38, the two against each other 0.84.
- Against the Steamer full-season file on disk, for 2026 players who were added or dropped: rank correlation 0.85 for PA, HR, R and RBI, 0.78 for SB, 0.72 to 0.74 for IP, W and K, 0.62 for saves, 0.51 for AVG, 0.43 for ERA.
- It gives fringe hitters too much playing time: 355 PA on average against Steamer's 243.

What it cannot do: read depth charts, role changes, injuries or minor-league numbers, or update during the season. The tool's Steamer rest-of-season file does all of that daily. A blend of pace with a frozen projection therefore credits pace with information the live projection already has. The 2026 check above used real projections that were weeks old on most dates, so it leans the same way, by less. The one clean test is a season of saved projection files, which the weekly capture job proposed in the November review would produce.

## Data limits

- **Team counts.** The standings files show 15 AYRL teams in 2021 to 2023, 13 in 2024 and 2025, 12 in 2026 (`league_config.py` lists 12 for 2021 to 2023). The SGP denominators are the engine's 12-team values for every season, as the task specified. A deeper league has a thinner free-agent pool, which may be part of why 2021 looks different. Splitting at 2023 changes little: the base rate is 56% in both halves, FAAB per unit 0.042 and 0.058.
- **Player matching.** 1,968 player-seasons were matched to MLB ids from season rosters. None went unmatched. Twelve player-seasons needed a hand-checked spelling (eight names: Jake Junis, Josh H. Smith, Logan Taylor Allen, Zach Thornton and four more). Nine were same-name cases settled by the club CBS prints beside the name (Luis Garcia, Luis Ortiz, Luis Castillo, Max Muncy). Four came from the MLB people search. The list is in `tables/t0_id_exceptions.csv`.
- **Game logs.** All 1,968 downloaded. 35 add or drop rows belong to players who did not appear in the majors that season; they score zero.
- **No history.** 547 of 3,971 add and drop rows (14%) are players with no big-league line in the prior three seasons. Their projection is the league mean.
- **Pairs.** The brief counted 786 add-and-drop pairs. Transactions with exactly one add and one drop number 781. Eight adds in 2021 and 2022 sat in transactions with several players and were not paired.
- **Rate baselines.** AVG, ERA and WHIP are scored against each season's own average for rostered-level players. Using the engine's fixed fallbacks (.251, 3.90, 1.225) moves no pooled figure by more than half a point.
- **What counts.** Realized SGP assumes the player was in the lineup every day he was rostered. AYRL uses 22 of the 30 MLB clubs; a player's stats count here wherever he played. CBS records only winning bids.
- **Concentration.** Trade Winds made 201 of the 781 swaps. Four teams made 59% of the swaps that count for direction.
- **One projection per season.** Every "projection only" number is the stand-in's. No claim here is about Steamer.

## Follow-ups seen along the way (not fixed)

- `player_aliases.json` lacks the eight CBS spellings above. "Zach Thornton" is why the audit's 2026 swap table shows him with no stats.
- The tool has no way to tell the two Max Muncys apart by name. One 2026 swap in the audit's table was scored against the wrong one.
- `league_config.py` gives 12 teams for 2021 to 2023; the standings files give 15.

## Files

- `run_all.py`: the one script. The constants under test are written into it (the October 3 commit and the November 27 anchors), so the tables do not move while `move_value.py` is edited. It also reads `move_value.py` at run time, checks that its own pace-weight and schedule formulas match the file's, and scores any schedule that matches neither pinned version as an extra row.
- `data_layer.py`: transactions, MLB ids, season totals, game logs, SGP.
- `standin.py`: the stand-in projection.
- `features.py`: what was known on each move date, what happened after, and the rules under test.
- `tables.md`, `tables/`, `key_numbers.json`: output. `tables/swaps_scored.csv` and `tables/t3_paid_adds_scored.csv` hold every scored swap and paid add.
- `cache/`: downloaded MLB data (ignored by git).
