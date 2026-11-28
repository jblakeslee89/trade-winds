# Trade Winds Prediction Tools: Review After the October Fixes

November 27, 2026

> **Corrected the same day.** A six-season backtest run after this review changed several of its figures, including three that had gone into the code. Read [Corrections from the six-season backtest](#corrections-from-the-six-season-backtest) before quoting any number below.

## Where things stand

The October 3 audit graded every prediction tool against the 2026 season, and three commits that day applied most of its recommendations. The code is in good order: all 340 move-evaluator tests and all 54 weekly-tool tests pass (14 simulation tests skip because the season is over), and the tests no longer write to the real model files.

That audit graded the old tools. This review asks what it could not: do the replacements work, and what is still open? I re-scored the new code against the same 2026 results, checked each tuned constant against the evidence behind it, and used the six seasons of transaction logs where one season was too thin. Everything ran in a scratch copy; nothing in the project changed except this file and the four scripts in [followup/](followup/).

The findings in brief:

- The core methods (the projection blend and SGP values) are right, and the October cuts were right. Nothing here argues for a rebuild.
- Two of the new pieces are weaker than their write-ups say: the swap verdict and the FAAB max bid. Both sit in the part of the tool that won the title.
- The draft-value changes helped a little, measured on the season they were tuned on.
- Every new constant was fitted on one 12-team season. The 2027 data needed to test them will not be saved unless the logging is fixed before Opening Day.

## Summary

| Tool | State after October | What I found | Call |
|---|---|---|---|
| Swap verdict (add A, drop B) | Rest-of-season projection blended 50/50 with current pace | Direction right 54% of the time. Always trusting the swap scores 61% | Change the framing now; refit on six seasons |
| FAAB max bid | Edge over the best free agent, divided by SGP per unit (0.15, 0.05, 0 by weeks left) | The same edge prices at 4 units, then 11, then 40, across two dates. The edge estimate has no measured accuracy for early paid adds | Fix |
| Year-to-date stats behind "pace" | Read from a cached Fangraphs file | No pace for anyone under 50 PA or 10 IP. No check on the file's age | Fix (small) |
| Evaluation log | Unchanged | Records the added player only. Nothing on the drop, the pace, the verdict or the max bid | Fix before Opening Day |
| Standings forecast | Current standings lead, with a range fitted on 2026 | Right call. The model behind it still has no demonstrated skill. One candidate improvement tested here and failed | Keep as is |
| Draft values | ATC/Steamer playing time, 25% shrink, saves at 67% | Rank correlation with realized value 0.47 to 0.51, average miss $7.22 to $6.98, in sample | Keep; test on earlier seasons |
| Rest-of-season projections | Still mixes ZiPS-DC and Depth Charts rates with Steamer | The audit found Steamer alone slightly better; not applied | One-line change |
| Injury model | Trained on 2023 to 2025 | 2026 not added; still under-predicts IL time for regulars | Retrain |
| Agent-based simulation | Frozen | About 3,700 lines, plus the clearing-price model kept only for it | Leave frozen |

## The swap verdict

This is the tool that matters most, and the October rework did less than the commit message suggests.

### What the numbers say

The October change blends the projection with current pace, with the pace weight rising to 0.5 at 100 PA or 30 IP. I re-scored it on the 145 league swaps saved by the audit (144 have complete data; direction is scored on the 119 where the result was at least a quarter of an SGP either way).

| Rule | Direction right | 90% interval | Rank correlation with result | 90% interval |
|---|---|---|---|---|
| Projection only (the old tool) | 47% | 40 to 55 | 0.05 | -0.10 to 0.21 |
| Current pace only | 56% | 49 to 64 | 0.20 | 0.04 to 0.35 |
| 50/50 blend (shipped) | 54% | 46 to 61 | 0.23 | 0.07 to 0.37 |
| Always say the add is better | 61% | 53 to 68 | n/a | n/a |

The blend is better than projections alone at ranking swaps, and that gain is probably real (it holds in 93% of bootstrap resamples). It is no better than pace alone. Choosing the weight on eleven teams and scoring the twelfth gives a weight of 0.3 to 0.5 every time and a correlation of 0.17, so 0.5 is a reasonable setting and the 0.23 is a little flattering.

On direction, no rule beats the base rate. Managers drop players for reasons the data cannot see, so 61% of swaps come out ahead. A verdict has to beat that to be worth reading, and the shipped one scores 54%.

The skill is confined to April and May, and to your own moves:

| Slice | Swaps scored | Projection only | Pace only | Blend |
|---|---|---|---|---|
| Before June 1 | 46 | 52%, 0.16 | 63%, 0.30 | 65%, 0.38 |
| June 1 on | 73 | 44%, 0.03 | 52%, 0.07 | 47%, 0.02 |
| Trade Winds | 49 | 41%, -0.06 | 61%, 0.32 | 63%, 0.35 |
| Other 11 teams | 70 | 51%, 0.14 | 53%, 0.10 | 47%, 0.14 |

After June 1 nothing predicts which swaps work. For the other eleven teams the blend does no better than the old rule. The gain on Trade Winds swaps may partly reflect that you already choose by current form, so the blend agrees with you more often. With 49 swaps I cannot separate that from a real effect.

The two kinds of verdict are not equally trustworthy. When the blend says "gain" (39 swaps), the swap was a gain 72% of the time, against a base rate of 61%. When it says "loss" (46 swaps), the swap was a loss 46% of the time, against a base rate of 39%. A "loss" verdict is still wrong more often than right.

One note on the record: the committed backtest script ([decisions/swap_rule/backtest.py](decisions/swap_rule/backtest.py)) scores a different family of rules, prints no usable correlations, and tops out at 50% on direction. The 0.26 quoted in the commit message and in `move_value.py` does not come from any committed script. My recomputation gives 0.23, so the figure is about right, but the script should be replaced with one that produces the numbers the code cites. [followup/swap_rules.py](followup/swap_rules.py) does.

### Why the injury and demotion flags did nothing

The audit found that dropped players who later lost time to injury or a lost role were projected at 3.0 SGP and delivered 0.2. That classification was made after the fact. On the day of the drop, the IL or sent-down flag was present for 5 of 144 dropped players, and low recent playing time for 4. Among the 32 drops in that "injury or lost playing time" group, the flag fired once. The collapse mostly came after the drop, or the manager acted on news that transaction data and box scores do not carry. Status flags cannot fix this bias. A flat lean toward the add can: adding 0.75 SGP to every blended estimate raises direction accuracy to the base rate, which is another way of saying the tool has not yet learned anything the manager does not already know.

### Three problems with the pace input

1. **The pace data has a floor.** `data/actuals` is fetched with a 50 PA and 10 IP minimum. A call-up, a player back from the IL, or a reliever in April has no year-to-date line, so his pace weight is zero and the verdict falls back to projection only. The weight is meant to rise smoothly from zero; in practice it jumps from 0 to 0.25 at 50 PA.
2. **Nothing checks the file's age.** `move_value.py` reads the cached file directly and keeps it in memory for as long as the dashboard stays open. Pace is computed with today's date, so a week-old file on April 20 shows every player at 73% of his true pace, and 86% on May 15.
3. **Pace is applied to every category equally.** The projections audit found that season-to-date numbers add almost nothing for AVG, HR, RBI, ERA and wins until late in the year, and a good deal for saves, steals and strikeouts. The swap blend gives pace up to half the weight in all ten. My reading, untested: pace helps swaps because it carries playing time and role, which projections are slow to update, and its rate information is mostly luck. If so, the better design takes volume and role from recent usage and keeps rates from the projection.

## The FAAB max bid

### The price jumps on two dates

The schedule is a step function. For the same 0.6 SGP edge with 40 units on hand, on 2027 dates:

| Date | Weeks left | SGP per unit | Max bid |
|---|---|---|---|
| May 22 | 18.1 | 0.15 | 4 |
| May 24 | 17.9 | 0.05 | 11 |
| July 31 | 8.1 | 0.05 | 11 |
| August 2 | 7.9 | 0.00 | 40 |

From August 2 the tool tells you any player with a positive edge is worth your whole balance. The code comment explains the logic (units have no remaining value), and the logic is consistent, but the output will mislead. I hold this one firmly.

### The middle step is not in the data

The audit's own table shows 0.16 SGP per unit with 18 or more weeks left, then -0.02 at 12 to 18 weeks and +0.02 at 6 to 12. Everything under 18 weeks pools to -0.006, with an interval from -0.04 to 0.03. The 0.05 for June and July averages two monthly figures of opposite sign (-0.11 on 64 units and +0.14 on 49). That is a judgment call and a defensible one; I would not present it as measured.

What a paid pickup produced per week held roughly steady all season (0.16 to 0.23 SGP a week). Return per unit fell mainly because fewer weeks remained. That argues for a schedule that declines smoothly with weeks left.

### The edge estimate is weakest when units are worth most

The max bid divides the tool's estimate of a player's edge by the unit price. How much of that estimate shows up in what the player produces?

| Adds | n | Realized SGP per 1 SGP estimated | Correlation |
|---|---|---|---|
| All, before June 1 | 167 | 0.30 | 0.19 |
| All, June 1 on | 205 | 0.76 | 0.52 |
| Paid, before June 1 | 110 | 0.05 | 0.03 |
| Bids of 5 units or more | 67 | 0.11 | 0.09 |

Before June, the quarter of adds the tool rated highest (6.6 SGP estimated) delivered 3.9, about the same as the middle of the pack. For paid adds before June, the tool's estimate had no relationship to the result. That is the window in which a unit is worth the most and in which the audit tells you to spend 60 to 70% of the budget. The max bid in April and May is a number with no measured accuracy divided by a constant.

Two caveats. These estimates come from the audit's reconstruction, which had only the April 27 projection file for early-season moves. The shipped rule also adds pace and closer roles, which were not in that reconstruction. Neither is likely to rescue the early number: pace has no measurable accuracy for early paid adds either (correlation 0.13), and the players in question are call-ups and new closers with little history.

### What six seasons add

Winning bids are stable: the median paid bid was 3 units in every year from 2021 to 2025 and 2 in 2026, and the 90th percentile ran from 9 to 15. The bid reference table that replaced the models is well supported. The league spent 41 to 66% of its units by the end of May depending on the year, so the audit's target of 60 to 70% by Memorial Day sits at the top of what this room does.

## The standings forecast

Leading with current standings and an honest range was the right fix. Three notes.

**The model's projected movement still has no demonstrated skill.** On five 2026 dates, the correlation between the move the model predicted and the move that happened ran from +0.20 in early June to -0.67 on August 10. The October commit added bias multipliers and widened the simulated range by 2.2 times, but nothing re-scored the model afterwards, and with rerun inputs for only two dates nothing could.

**I tested the obvious improvement and it failed.** The audit reported a 0.69 correlation between fees paid after June 3 and beating the June projection, which suggests adding manager activity to the forecast. Activity is certainly a stable trait: across 81 team-seasons since 2021, first-half adds correlate 0.60 with second-half adds, and a team's activity rank carries over from one year to the next at 0.67. But the forecast can only use activity it has already seen. In 2026, adds made up to a given date correlated between -0.14 and +0.12 with the standings change after that date. The audit's figure used activity after the date, and contending teams keep making moves while beaten teams stop. Across six seasons, first-half adds correlate 0.25 with final points and second-half adds 0.57, which is the same pattern. Do not add an activity term.

**The range is fitted on twelve outcomes.** The same twelve final scores sit behind all eighteen snapshots, so the formula has closer to 12 observations than 216. It is a sound placeholder. If CBS serves past standings by date (the scraper only requests the season-end page, so I could not confirm it), 2021 to 2025 would add about 70 team-seasons and settle the question.

A minor point: the saves multiplier of 1.15 was fitted on a season the audit itself calls unusual for closer turnover. Recheck it by June.

## Draft values

I ran the current code on the preseason projection files and scored it against what players returned.

| Players | Measure | Draft-day values | Current code |
|---|---|---|---|
| Drafted (275) | Rank correlation | 0.47 | 0.51 |
| Drafted (275) | Average miss | $7.22 | $6.98 |
| All valued or productive (404) | Rank correlation | 0.30 | 0.36 |
| Drafted pitchers (107) | Rank correlation | 0.39 | 0.41 |
| Drafted | Realized $ per $1 of value | 0.54 | 0.62 |

A modest improvement, and an in-sample one: the changes were tuned on this season. Values are still too spread out (a perfectly calibrated tool would return $1.00 per $1.00), which the audit expected when it chose the conservative end of the shrink range. I would not shrink further on 2026 alone. The room's price forecast cannot be tested at all until a full auction is recorded.

## Projections and injury: what was left open

- **Rest-of-season blend.** `ROS_BLEND_WEIGHTS` is still Steamer 50, ZiPS-DC 30, Depth Charts 20 on rates. The audit found Steamer alone 2 to 4% more accurate on player value and 6 to 14% on saves at all three test dates; it traced the gap to the other two files being stale full-season lines. Small gain, one-line change.
- **Injury model.** `il_panel.py` still trains on 2023 to 2025. Adding 2026 and recalibrating for regulars (43% predicted, 53% observed) was recommended and not done.
- **Closer chart.** The age warning was added. The file on disk dates from July 3, and nothing refreshes it on a schedule.

## One season of evidence, and the next one is not being saved

The tool now depends on these constants, and each was fitted on 2026 alone:

| Constant | Value | Fitted on |
|---|---|---|
| Pace weight | Up to 0.5 at 100 PA / 30 IP | 145 swaps |
| SGP per FAAB unit | 0.15 / 0.05 / 0 | 218 paid adds |
| Draft value shrink | 25% toward the mean | One draft |
| Saves counted at | 67% | 22 projected closers |
| Rest-of-season bias | HR, R, RBI 0.96; SB 0.93; SV 1.15 | 12 teams from July 4 |
| Standings range | 17.9 x remaining^0.64 | 12 teams |
| Simulation spread | x 2.2 | Two rerun dates |
| Saves by closer role | 24 / 4.2 / 2.2 a season | 30 clubs from July 4 |

None of these is unreasonable. All of them need a second season, and the second season will only count if the inputs are saved as it happens. Today they are not:

- Rest-of-season projection files are overwritten on each refresh. The audit could rebuild beliefs for three dates only.
- The forecast snapshot and roster copy are saved only when someone runs the forecast.
- The one scheduled job is the Sunday Moves & Money email. It saves no projections, standings, rosters or closer chart.
- The evaluation log records the added player's SGP and the bid. It has 43 lines, the last from July 3, and only 3 of your 85 adds went through the evaluator at all.

## Recommendations

### Before Opening Day (high confidence)

1. **Add a weekly capture job and score every league move as it happens.** On the same Sunday schedule as the email: save the rest-of-season projection files, rosters, standings, closer chart and year-to-date stats under a dated folder, then run every add and drop in the league that week through the evaluator and append the full result (both players, projection and pace values, weight, verdict, max bid, best free alternative, flags). That yields about 370 scored moves a year without relying on anyone to click, and makes the October 2027 audit exact. This is the most valuable change on the list.
2. **Fix the year-to-date stats input.** Fetch with no PA or IP minimum, refuse or refresh a file more than a day old, compute pace at the file's date, and reload the file when it changes.
3. **Reframe the swap verdict.** Keep "gain" as a confirmation. Replace the two "loss" verdicts with "not confirmed", and show the base rate beside it (about 6 in 10 league swaps came out ahead). Lead the screen with the ranking of available pickups, where the tool has measured skill (rank correlation 0.40 to 0.44 with results).
4. **Smooth the unit price and keep the max bid finite.** Interpolate between the fitted points and put a small floor under the price. Before June, show the bid reference table as the main guide and the computed max bid as secondary, or shrink the edge to about 30% of its face value before pricing.
5. **Apply the two leftovers:** Steamer-only rest-of-season weights, and the injury model retrained with 2026.
6. **Replace the swap backtest script** with one that prints the figures the code quotes.

### This winter (medium confidence; the work that could raise accuracy)

7. **Rebuild the swap and FAAB tests on six seasons.** The transaction logs for 2021 to 2026 hold 2,324 adds, 1,296 paid adds and 786 add-and-drop pairs, against 145 scored swaps today. What is missing is player performance by date and a projection for the earlier years. The MLB Stats API supplies game logs for free (the audit's data layer already fetches them for 2026), and a simple projection built from the prior three seasons can stand in for the Fangraphs files that were never saved. With that in hand, test the pace weight by category and by month, the "volume from recent usage, rates from projection" design, the unit price schedule, and whether the 61% base rate holds from year to year.
8. **Score draft values on earlier seasons** if preseason projection files for 2023 to 2025 can still be obtained. Until then, treat the 25% shrink and the 67% saves figure as provisional.

### Leave alone

- The 45/35/20 blend, the SGP method, the 67/33 split and the standings-first forecast.
- The frozen simulation. It costs nothing while frozen.
- No activity term in the forecast, and no further shrink on draft values, on the evidence of one season.

## Update, November 27: the before-Opening-Day fixes are in

The six fixes listed under "Before Opening Day" were made the same day, in the working tree. The summary table and findings above describe the code as it stood before them.

| Fix | What changed |
|---|---|
| 1. Weekly capture | New `weekly_capture.py`: refreshes and archives every input under `data/weekly/<year>/<date>/`, saves a forecast snapshot, and scores every league add, drop and swap once into `data/league_history/move_scores_<year>.jsonl`. The evaluator also logs every evaluation in full to `move_eval_log.jsonl`. The schedule file `com.tradewinds.weekly-capture.plist` is written and not installed |
| 2. Year-to-date stats | The cache now holds every player and records when it was fetched. Pace is measured to the last day the stats cover, the file reloads when it changes, and a warning shows when it is more than two days behind. A second bug turned up here: saved innings were converted twice, so 79.2 innings read as 81.1. Fixed |
| 3. Swap verdict | A negative reading on a swap shows as "Not confirmed", with the 2026 hit rates beside every swap verdict. The summary leads with the ranking of free agents and where the pickup sits in it |
| 4. FAAB price | The unit price runs smoothly from 0.15 to a floor of 0.02, so the max bid moves by at most a unit or two a day and never jumps to the whole balance. Before June the record of past bids leads and the computed max bid is labelled a rough guide |
| 5. Leftovers | Rest-of-season rates come from Steamer alone (the other two feeds still set the simulated spread). The injury model is retrained on 2023 to 2026 |
| 6. Backtest script | `decisions/swap_rule/backtest.py` now prints every figure the code quotes and checks them against the constants in `move_value.py` |

Two things the fixes did not change. Retraining the injury model moved it very little (held-out accuracy 0.58 on 2026, 0.60 pooled), and it still has no playing-time input, so the under-prediction for regulars remains. And the shape of the unit price is still fitted on one season; the six-season backtest is the place to settle the anchor values.

## Corrections from the six-season backtest

The review's seventh recommendation was carried out the same day: [six_season/FINDINGS.md](six_season/FINDINGS.md) scores 781 swaps and 1,296 paid adds from 2021 to 2026. I reran it independently and every headline number reproduced. It corrects this review in five places.

| This review said | Six seasons say |
|---|---|
| 61% of swaps come out ahead | 56% (53 to 60). Part of the 2026 figure was scoring: the SGP denominators were rebuilt in October, and three swaps had been matched to a missing or wrong player |
| A "gain" reading was right 72% of the time and a negative one 46% | 63% and 50% for the same blend |
| The blend's skill is confined to April and May | It sits from June on in five seasons of six, and before June in three |
| Pace probably helps through playing time and role, with rates mostly luck (flagged as untested) | The reverse for swaps: most of the gain comes from how the two players have performed. Taking playing time from recent usage and rates from the projection did worse than pace |
| A unit buys about 0.17 SGP with 18 or more weeks left | 0.065 (0.025 to 0.114). Half of the 2026 figure traced to one comparison group of four pitchers |

What stood: the blend beats projections alone, no rule beats the base rate on direction, a negative reading is a coin flip and should not be shown as a loss, and large bids return little per unit.

What it added: a higher pace cap did better (0.75 beat 0.5 by 0.03 in rank correlation and 2 points on direction), and the size of a bid mattered more than its timing. Bids of 1 to 4 units returned 0.14 SGP per unit; bids of 5 or more returned 0.023 at any point in the season, and took 77% of all units spent.

One caution on the pace result. The earlier seasons were scored with a stand-in projection that never updates in season, which credits pace with what Steamer's daily file already knows. On the audit's own 2026 table, caps of 0.5 and 0.75 are indistinguishable (54% and 0.23 against 55% and 0.21).

Applied to the code on John's go-ahead:

- `PACE_WEIGHT_MAX` raised from 0.5 to 0.75.
- The three figures quoted beside a swap verdict set to the six-season values for that cap: 56% base rate, 64% for a positive reading, 54% for a negative one.
- The unit price left at 0.15 early and described as what a unit buys in a small early bid. The backtest recommends 0.065 only together with a shrink of the early edge estimate, because lowering the price alone would raise every early max bid 2.3 times. The only shrink factor on hand comes from 2026 alone, so the number stays for now.
- The bid-size record added to the evaluator's summary, with a caution on any bid above 4 units.

## What I did not check

The room's price forecast (no price log exists), the live scrapers (nothing to scrape in November), the dashboard screens themselves, and the weekly email beyond its tests. The draft-value re-score matched 1,035 of 1,191 players by ID; the rest were scored as $0.

## Reproducing the numbers

Each script prints to the terminal and writes nothing.

```bash
/opt/anaconda3/bin/python3 move_evaluator/audit/2026/followup/swap_rules.py
```

```bash
/opt/anaconda3/bin/python3 move_evaluator/audit/2026/followup/adds_and_activity.py
```

```bash
/opt/anaconda3/bin/python3 move_evaluator/audit/2026/followup/draft_rescore.py
```

```bash
/opt/anaconda3/bin/python3 move_evaluator/audit/2026/followup/calendar_checks.py
```
