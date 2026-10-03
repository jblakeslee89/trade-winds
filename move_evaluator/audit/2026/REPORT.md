# Trade Winds 2026 Model Audit and 2027 Plan

Prepared October 3, 2026, after Trade Winds won AYRL with 88.0 points (Big Reds Roids 82.0, Legacy 79.5).

## The short version

The tool's foundation is sound, and you should keep it. The projection blend and the dollar-value method held up as well as anything we could test them against, including the methods in the published research. No rebuild is needed.

Most of the clever layers on top of that foundation did not help. The bid-prediction model, the playing-time confidence grades, the volatility discount, the position-scarcity bonuses, the forecast's simulated ranges and the agent-based league simulation all failed to beat simple rules once we checked them against what actually happened. Several did worse than simple rules.

Trade Winds did not win at the draft. Measured by what its drafted players produced, the Trade Winds draft ranked 7th of 12. The title came from in-season work: 85 pickups, 9 trades, early and cheap FAAB bids, and buying nearly all of the team's saves off the waiver wire. That work was worth about 23 standings points beyond what the draft roster would have scored. The tool's move evaluator would have argued against roughly two-thirds of those moves, and in hindsight the moves were right more often than the tool.

So the plan for 2027 has two parts: make the parts that matter most (playing time, the move evaluator, FAAB pricing) more accurate, and cut the parts that add complexity without adding accuracy.

## How we tested it

We pulled the final 2026 data: final CBS standings, all 833 transactions, final rosters, and full-season stats from Fangraphs. Every refresh of the projection files during the season was saved in git, so we could rebuild exactly what the tool believed on draft day (March 22) and at several points in season, then score those beliefs against what happened.

Five separate audits ran in parallel, one per area: projections, valuation and the draft tool, the season forecast, FAAB economics, and the in-season decision tools. Each compared the tool against a simple baseline (for example "assume current standings hold" or "use the median bid"), because a model only earns its place if it beats the simple answer. The detailed write-ups, tables and scripts are in the five folders under [audit/2026](./).

One caution applies throughout: this is one season, twelve teams. A difference of a few percent can be luck. Where a finding rests on thin evidence, the report says so.

## Report card

| Part of the tool | Verdict | The evidence in one line |
|---|---|---|
| Projection blend (ATC 45 / Steamer 35 / ZiPS 20) | Keep | Optimized weights gained under 0.3% and did worse on held-out data |
| Playing-time source (Fangraphs Depth Charts) | Fix | Top hitters got 87% of projected plate appearances, top pitchers 78% of projected innings |
| In-season rest-of-season projections | Keep, simplify | Beat every simple baseline; Steamer alone beat the tool's three-file mix |
| Dollar values (SGP method, 67/33 hitter/pitcher split) | Keep, tune | No alternative method beat it; but values are too spread out at the top |
| Volatility discount, scarcity bonuses | Cut | No measurable effect, or slightly harmful |
| Playing-time confidence grades | Cut | Predicted nothing (no better than a coin flip) |
| Draft-board injury label | Fix | Was fed zeros for injury history; scored at chance |
| Move evaluator (pickup/drop verdict) | Fix | Got the direction of a swap right 41 to 46% of the time; a simple "current pace" rule got 61% |
| Marginal-points verdict | Demote | Was wrong more often than plain SGP when the two disagreed |
| FAAB bid models | Replace with a simple table | No model beat "the typical winning bid is 2 to 3 units" |
| FAAB unit value in move scoring | Fix | About 10 times too generous, and ignores the calendar |
| Season standings forecast | Rework | Less accurate than assuming current standings hold, on 19 of 21 dates |
| Forecast ranges (Monte Carlo) | Replace | 80% ranges caught 3 to 5 of 12 teams instead of about 10 |
| Agent-based league simulation | Freeze | No accuracy gain; about 3,700 lines of code |
| Closer depth chart | Keep, refresh weekly | Named the current closer correctly for 23 of 30 teams; never refreshed after July 3 |
| Strategy tab | Keep | Its "price of the next point" logic drove the deadline brief |

## What actually won the league

This matters for deciding where to spend effort next year.

**Draft value explained almost none of the final standings.** The tool's preseason value of each team's draft had essentially zero relationship with where teams finished (it explained about 2% of the differences). What the drafted players actually went on to produce explained about half. The rest came from in-season management and luck. Stompers had the best draft by production (93 points if they had kept their 23 players all year) and finished 5th. Trade Winds had the 7th-best draft and finished 1st.

**Trade Winds' stars underdelivered and its cheap picks carried the draft.** Witt, Tucker, Guerrero, Caminero and Skubal cost $201 and returned about $101 of value. Moreno, Caglianone and Burns (about $4 to $5 of preseason value each) each returned about $19. Canzone and Caballero, bought for $1, returned about $12 each.

**Churn paid.** The players Trade Winds added out-produced the players it dropped by about 42 standings-gain points (roughly one standings point each) over the rest of the season, and trades added about 14 more. Across the league, teams that kept making moves after June beat their June forecasts; the correlation between fees paid after June 3 and beating the June projection was 0.69. Trade Winds paid $2,250 in fees, 27% of the league total, and got about one standings point per $65 spent on drops.

**Saves came from the waiver wire.** Only 37% of all MLB saves went to pitchers who were closers on Opening Day. Trade Winds got 60 of its 62 saves from pitchers who were not closers on Opening Day, almost all picked up in season. Historically, preseason closers keep 57 to 73% of saves, so 2026 was unusually volatile, but the direction holds every year.

**Early, cheap FAAB bids were the best value in the league.** More on this below.

## The draft tool

### What worked

The dollar-value method is fine. We tested it against z-scores, a direct "how many standings points does this player add" simulation, and NFBC market prices. All landed within a hair of each other, and none beat the tool by more than random variation. This matches the published research: a Fangraphs test of 13 valuation systems across 50 leagues found the top methods "remarkably similar," with SGP narrowly first. The 67/33 hitter/pitcher split is also right; every method we tried implied 64 to 71% for hitters, and expert auctions typically land at 63 to 70%.

### What went wrong

**Star values were too high, for two reasons that stack.**

First, playing time. The tool takes each player's plate appearances and innings from Fangraphs Depth Charts. Depth Charts gave the top 300 hitters about 58 too many plate appearances on average, and the top pitchers about 23 too many innings. Nearly all of the shortfall in counting stats (home runs came in at 82% of projection, strikeouts 77%) was playing time, not talent; per plate appearance, projections were close. Fangraphs' own writers have noted that Depth Charts tends to give stars a full season because readers react badly when they don't. Steamer's own playing time came in almost exactly right for hitters.

Second, the room. AYRL paid 20 to 36% above tool value for the top 30 hitters, and those players then returned only about half their tool value (hitters valued $31+ returned 52%). This is the textbook winner's curse: when twelve people bid, the winner is usually the one who overestimated the player. Judge cost $50 and returned $3 of value; Crochet cost $33 and returned nothing.

**Pitchers were close to unpredictable.** The tool's pitcher rankings had almost no relationship to how pitchers actually finished (rank correlation 0.08). A third of all pitcher value came from players nobody drafted.

**The cosmetic adjustments did nothing.** The volatility discount moved values by 20 to 50 cents and had no relationship to outcomes. The catcher scarcity bonus made catcher values slightly worse.

**Bugs:** the playing-time adjustment rescales hits but not at-bats, which inflates projected batting average (by about 21 points at the team level). The draft-board injury label was fed zero injury history for everyone. The SGP denominator file was never refreshed after it was first built, and its WHIP value doesn't match its own data.

**The draft log captured 12 of 276 picks.** Five of those 12 have the wrong team, including "White Knights," who left after 2025. CBS records who drafted whom but not prices. Without a full price log, we can't properly tune the tool to how this room bids.

### Recommendations for the 2027 draft

1. **Take playing time from the ATC/Steamer average instead of Depth Charts**, or cut Depth Charts volume to about 85% for hitters and 80% for pitchers. This lowered hitter value error about 8% in testing. (High confidence.)
2. **Compress the spread of values.** Pull each player's value 25% of the way toward the average, then rescale so the total still equals $3,120. That takes about $5 to $10 off each star and moves it to the middle tier. (Medium confidence, one season of evidence, consistent with the winner's-curse research.)
3. **Let other teams buy the top 30 hitters.** Cap your bids on them at about tool value. Target hitters ranked roughly 61 to 100, who sold at about 83% of value. This is likely the largest edge available at the table. (Medium confidence.)
4. **Spend lightly on pitching.** Keep the 67/33 split for valuation, but at the table lean slightly toward hitters, and plan to find pitching on the wire. (Low to medium confidence.)
5. **Value preseason closers at about 65 to 70% of their projected saves.** (Medium confidence.)
6. **Remove the volatility discount and the scarcity bonuses.** Fix the at-bats bug, the injury input, and rebuild the denominators using 2023 onward (stolen bases changed after the 2023 rule changes). (High confidence on the cuts and bug fixes; the denominator change moves values less than $1 on average.)
7. **Record the whole auction.** Assign one person who is not bidding to enter every lot in the draft tracker, with an on-screen "X of 276 recorded" counter and checks that stop any team going over $260 or 23 players. Reconcile against Ken's sheet before the room breaks up. (High confidence; every future calibration depends on it.)

## Projections in season

The rest-of-season projections did their job. At every point we could test (late April, early July), they predicted the rest of the season better than prorating the preseason projection, better than a player's current pace, and better than a blend of the two.

Two refinements:

- **Use Steamer alone for rest-of-season numbers.** The other two rest-of-season files the tool mixed in turned out to be stale full-season lines, and Steamer alone was more accurate, especially for saves (18 to 30% better).
- **Give recent performance more weight only where it predicts.** For batting average, home runs, RBI, ERA and wins, season-to-date stats barely improved the forecast until late August. For saves, steals and strikeouts they mattered much earlier; for saves, the best mix by late April was about two-thirds recent usage. This lines up with the research on how quickly different stats become reliable: strikeout rate settles in about 60 plate appearances, batting average on balls in play takes most of two seasons.

## The move evaluator

This is where the tool most needs work, and it's the part that matters most, because in-season moves won the title.

**The problem.** When you consider a swap (add player A, drop player B), the tool compares their projections. But players get dropped for a reason: an injury, a demotion, a lost closer job. Projections are slow to catch up to those changes, so they keep rating the dropped player as if nothing happened. Across 145 league swaps, the tool overrated the dropped player by about 0.8 SGP on average. Dropped players who had lost playing time or were hurt were projected at 3.0 SGP and delivered 0.2.

The result: on the direction of a swap (is A better than B going forward?) the tool was right 41 to 46% of the time. Simply comparing the two players' current pace was right 61% of the time, the same rate as your own choices. When the tool disagreed with you, you were right 65% of the time.

The projections themselves are useful. For ranking which pickup is best, they did better than current pace (rank correlation 0.40 to 0.44 vs 0.36) with smaller errors. The flaw is specific to the dropped player.

**Other problems found:**
- The evaluator's default mode used preseason projections all season (the in-season toggle defaults to off).
- A name-matching bug hid 10% of all league pickups from the evaluator, including the four biggest call-up bids of the year (58, 41, 31 and 25 units).
- The biggest single misses were closer-role changes (Varland, Baker, Uribe): the tool scored a reliever about to take over the ninth inning as a middle reliever.
- The marginal-points verdict, which adjusts value for where you sit in each category, was right less often than plain SGP when the two disagreed (29% vs 45%). The standings it worked from kept changing until September.
- Usage: the evaluator's log shows nothing after July 3. Only 3 of Trade Winds' 85 adds were run through it first. The deadline brief relied on the forecast and strategy tools.

**Recommendations:**
1. **Default to rest-of-season projections after Opening Day.** (High confidence.)
2. **Add a status check for the dropped player**: on the IL, sent down, lost the closer job, or playing time falling. When any applies, discount his projection heavily. Blend in current pace as the season goes on. (High confidence that this fixes the main bias; the exact weights need testing.)
3. **Fix the name-matching bug** so call-ups appear. (High confidence.)
4. **Add a closer-role flag** (any reliever with saves in the last 14 days), refresh the closer chart weekly with a visible "last updated" date, and cut the bonus for "first in line" relievers from 2 units to about 0.5; those pitchers averaged under 2 saves. (High confidence.)
5. **Show marginal points as context near the deadline and in September**, not as the headline verdict. (Medium confidence.)
6. **For trades, use a forecast what-if** (re-run the standings with the trade made) instead of the static comparison. That is what you actually trusted at the deadline. (Medium confidence.)

## FAAB economics

**Bid prediction.** Every bid model we tested, including the machine-learning model, failed to beat the plain rule "the typical winning bid is 2 to 3 units." The machine-learning model only looked good when it was told, after the fact, who won and how many units that team had. No model saw the big bids coming: all six late-season bids of 20 or more units landed above the model's top range. Part of the reason is the data: CBS records only winning bids, so no model can learn what the losing teams were willing to pay.

**What a unit was actually worth.** We measured what each paid pickup produced while on the roster, compared with the average free pickup.

| Bid | Pickups | Extra value per unit spent |
|---|---|---|
| $1 | 65 | 0.45 SGP |
| $2 to $4 | 86 | 0.11 |
| $5 to $9 | 39 | 0.09 |
| $10 to $19 | 18 | 0.04 |
| $20+ | 10 | 0.04 |

Timing mattered as much as price. Units spent before about Memorial Day returned 0.17 SGP each. Units spent after that returned essentially nothing; the 398 units the league spent in August bought no measurable value. This matches published FAAB research: a pickup's value shrinks with each week that passes, because there are fewer weeks left for him to produce.

**Trade Winds got this right.** You spent 61 units by the end of April and got the league's best return on FAAB, led by Varland (7 units), Moreno (1), Tolle (22) and Baker (7). Being nearly out of units in August cost almost nothing, because August units bought nothing for anyone. Legacy did the opposite (88 units in August, mostly on Garcia at 70) and got nothing for it; their gains came from $1 and $2 April bids.

**The tool's pricing is about 10 times too generous.** It treated one FAAB unit as worth about 0.8 SGP of full-season value. The market delivered about 0.085 on average. It also ignored the calendar, and credited call-ups with full-season stats they could no longer accumulate.

**Recommendations:**
1. **Replace the bid models with a simple display**: the typical winning bid (2 to 3 units) plus a table of what comparable call-ups and closers went for in past years. Same accuracy, much less code. (High confidence.)
2. **Price moves as rest-of-season value above the best free alternative, divided by what a unit is worth at that point in the season**: about 0.15 SGP per unit through May, 0.05 in June and July, and close to zero from August. That turns the evaluator's verdict into a usable maximum bid. (High confidence on the shape; the exact rates should be refit each October.)
3. **Plan to spend 60 to 70% of units by Memorial Day**, mostly in $1 to $5 bids, with about 15 units held through July for a closer change. At 2026 rates, moving 40 units from August to April and May is worth about 6 standings points. (High confidence on direction. One caveat from the research: this edge shrinks if the rest of the league starts doing the same.)
4. **Use the NFBC FAAB market as a "this one will go big" warning**, after adding a two-week freshness filter. It ranked AYRL prices better than anything else we tried. (Medium confidence, 42 pickups.)
5. **Keep making frequent swaps, each with a specific reason.** The average free swap gains only about 0.15 SGP, so a $25 drop needs a reason to expect better than average. (Medium confidence.)

## The season standings forecast

**The headline:** across the season, the forecast was less accurate than simply assuming the current standings would hold (average error 7.1 points per team vs 6.2). The part of the forecast that predicted which teams would rise or fall had no relationship with what actually happened. It projected Big Reds Roids to win through most of July and early August, and Legacy in mid-September.

That is less damning than it sounds: roto standings in a tight league are hard to predict from rosters, because rosters change constantly. The forecast's category totals were more accurate than simple pace. But the bottom line, "where will we finish," did not beat the standings.

**The forecast's ranges were far too narrow.** Its "80% likely" ranges contained the final score for only 3 to 5 of 12 teams, when they should contain about 10. Real errors were about 2.2 times the simulated spread. The simulation models luck within a fixed roster; it can't see trades, pickups, injuries to come, or closer changes, which are what actually moved the standings. The agent-based simulation, built to address exactly that, did not improve accuracy and gave the eventual champion lower title odds than the simpler model.

**Defects found:** a failed roster scrape on August 3 produced a team with no players, which corrupted every team's category ranks for that snapshot (one team was off by 50 points). Nothing checks that the standings file and projection file come from the same day; a stale projection file double-counts days already played, which fits a small persistent overcount seen all season. Two modules the forecast depends on were never committed to git (now fixed on this branch). The preseason forecast had no skill at all: it was worse than predicting 65 points for every team.

**Recommendations:**
1. **Lead with the current standings and an honest range.** Fitted on 2026, a realistic 80% range is about ±15 points at midseason, ±11 with 30% of the season left, and ±5 with 10% left. Show the forecast beside it, and grade it every week against "standings hold." Promote it back to the headline only if it starts winning. (High confidence.)
2. **Fail loudly on bad inputs**: stop if any team has fewer than about 20 players matched, or if the standings and projection files are more than a day apart. (High confidence.)
3. **Correct the known biases**: rest-of-season hitting stats ran about 4% high (steals 7%), saves about 15% low. (Medium confidence.)
4. **Save the full simulation output, input dates, and a copy of the rosters in every weekly snapshot**, so next year's audit is exact. (Medium confidence; needed for 2027 tuning.)
5. **Freeze the agent-based simulation**: keep the code, take it off the weekly run, and don't quote its title odds until it beats the simple model in a scored test. (Medium confidence.)
6. **Don't quote the preseason forecast as a standings prediction.** Use it for the auction only.

## Should we throw the model out?

No. The evidence points the other way: the foundation (blended projections, SGP values) is about as good as the available methods get, and the accuracy problems sit in specific places that can be fixed: playing time, the dropped-player bias, FAAB pricing, and forecast ranges. Most of the extra machinery built on top added complexity without adding accuracy.

One newer approach from the research is worth knowing about. Zach Rosenof's work on category leagues (G-scores and H-scores) adjusts player values for how uncertain each category is and for what your roster already needs. It was developed for fantasy basketball, and the paper on rotisserie scoring shows it rewards balanced teams. Our test of a related "standings points gained" method on 2026 data came out even with SGP, so it isn't worth a rebuild now. It's a reasonable thing to revisit after 2027 gives us a second season, especially for in-season decisions where your roster's needs matter most.

## Simplify the code

The move evaluator package alone is about 28,000 lines. These can go with no loss of capability, about 4,700 lines:
- `app_eval.py` (the old standalone app, unused)
- `dashboard/tabs/draft_tab.py` (orphaned, still budgets $100 instead of $260)
- `standings_context.py` (a third way of answering the marginal-points question)
- the Roster Audit tab (fold anything useful into Strategy)

Also simplify: the bid models (to a lookup table), the playing-time confidence grades, the volatility discount, the scarcity bonuses, and the old synthetic-label injury model.

## The 2027 plan

### Before anything else (this fall)
- **The weekly Moves & Money email will stop in 2027.** `ayrl_tool/run_weekly_auto.py` has the 2026 season's last Sunday hardcoded; every 2027 run will exit as "season over." Same problem in several other places with "2026" written in. Add a 2027 league setup (teams, dates, eligible MLB clubs) and make every module read the year from one place.
- Commit a weekly copy of the rest-of-season projections and rosters during the season, so the 2027 audit can be exact.

### Before the March draft
- Playing-time source change, value compression, star-hitter cap, closer discount.
- Fix the at-bats bug, the injury input, the denominator rebuild.
- Remove the volatility discount and scarcity bonuses.
- Draft tracker: one file format, safe saves, the recorder workflow, the 276-pick counter.
- Ask Ken for the 2026 auction prices if he has them.

### Before Opening Day
- Move evaluator: rest-of-season default, dropped-player status check, name-matching fix, closer flag.
- FAAB: time-based unit pricing, simple bid table, spending plan.
- Forecast: standings-first display with honest ranges, input checks.

### During the season
- Weekly closer chart refresh with a visible date.
- Grade the forecast against "standings hold" each week.
- Log every move evaluation and trade evaluation, so we can measure what the tool said against what you did.

## Things that need you

1. **Two model files were changed by a test run during the audit.** One of the helper audits ran the test suite, which retrained the bid models and overwrote `move_evaluator/models/bid_model_meta.json` and `clearing_price_meta.json` on this branch (it also created two `.pkl` files, which git ignores). The helper's own attempt to revert them was blocked, so I left them for you. They only affect this branch, not your main checkout. To restore them:
   ```bash
   git -C "/Users/johnpb89/Claude Projects/Trade Winds/.claude/worktrees/model-audit-tuning-707349" checkout -- move_evaluator/models/bid_model_meta.json move_evaluator/models/clearing_price_meta.json
   ```
   The underlying problem (tests writing to real files) is on the fix list.
2. **2026 auction prices.** If Ken has a sheet, it's the best data for tuning the draft tool to this room.
3. **A bylaws question for Ken:** do the 900-inning and 4,200-at-bat minimums apply per team or league-wide? Stompers finished at roughly 966 innings, so it matters if it's per team.
4. **Go-ahead to start building.** I haven't changed any model code yet. Everything above is a recommendation. Say the word and I'll start with the rollover fixes and the draft-side changes.

## Caveats

- One season, twelve teams. Small effects (a few percent, a dollar or two per player) are within luck.
- Rosters were never saved during the season; opening-day and midseason rosters were rebuilt from the transaction log (matching CBS on 10 of 12 teams in July and 270 of 274 draft picks).
- Rest-of-season projections were saved only for April 27 and July 1 and 3, so August and September decisions were scored with older projections.
- CBS's 2026 draft page was mislabeled for several teams and had no prices; draft rosters were rebuilt from transactions.
- Losing FAAB bids and traded units aren't recorded, which limits the bid analysis.

## Where the details are

- [Projections, playing time, injury](projections/FINDINGS.md)
- [Valuation and draft tool](valuation/FINDINGS.md)
- [Season forecast](forecast/FINDINGS.md)
- [FAAB economics](economics/FINDINGS.md)
- [In-season decisions and code health](decisions/FINDINGS.md)

Each folder has a single script that regenerates its tables.

## Sources

- [The Great Valuation System Test: The Results](https://fantasy.fangraphs.com/the-great-valuation-system-test-the-results) (Fangraphs; 13 valuation systems compared across 50 leagues)
- [2024 Projection Review: Batter Playing Time](https://fantasy.fangraphs.com/2024-projection-review-batter-playing-time) and [fWAR Projections and the Playing Time Problem](https://orangefire.substack.com/p/fwar-projections-and-the-playing) (playing-time overprojection)
- [Randomness, Stabilization, & Regression](https://blogs.fangraphs.com/randomness-stabilization-regression) (how quickly stats become reliable)
- [Fantasy Focus: Closer Attrition](https://www.baseballprospectus.com/fantasy/article/7790/fantasy-focus-closer-attrition/) and [Crowdsourcing: Beginning of Season Closers](https://fantasy.fangraphs.com/crowdsourcing-beginning-of-season-closers) (share of saves kept by preseason closers)
- [The Z Files: Auction Trends](https://commish.rotowire.com/baseball/article/the-z-files-auction-trends-38406) and [Expert League Auction Recap: 2017 LABR](https://www.baseballprospectus.com/fantasy/article/31329/expert-league-auction-recap-2017-labr-overview/) (hitter/pitcher spending splits, top-tier inflation)
- [Burger and Walters, the winner's curse in baseball](https://college.holycross.edu/RePEc/spe/BurgerWalters_WinnersCurse.pdf) and [Auction Theory for Fantasy Baseball](https://pitcherlist.com/auction-theory-for-fantasy-baseball/)
- [FAAB Optimization: Spend Early, Spend Often](https://tht.fangraphs.com/faab-optimization-spend-early-spend-often/) and [Don't Hoard Your Free Agent Budget](https://www.baseballprospectus.com/fantasy/article/16408/resident-fantasy-genius-dont-hoard-your-free-agent-budget/)
- Rosenof, [Improving Algorithms for Fantasy Basketball](https://arxiv.org/abs/2307.02188), [Dynamic Quantification of Player Value](https://arxiv.org/abs/2409.09884), and [Optimizing for Rotisserie Fantasy Basketball](https://arxiv.org/abs/2501.00933)
