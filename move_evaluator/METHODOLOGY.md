# Trade Winds: How It Works

A plain-language guide to the valuation systems behind the AYRL Draft Tracker and the in-season Move Evaluator.

# Part I: The Draft Tool

---

## 1. What This Tool Does

The draft tool takes three independent expert forecasting systems, blends them into a single projection for every eligible player, and converts those projections into a dollar value calibrated to the AYRL auction format ($260 per team, 12 teams, 23-man rosters). The dollar value reflects how much each player is "worth" relative to every other draftable player, adjusted for positional scarcity and how much the forecasting systems agree with each other.

---

## 2. The Three Forecasting Systems

We blend three projection systems, each with a different methodology:

**ATC (Average Total Cost)** receives 45% of the weight. ATC averages dozens of public projection systems and expert forecasts, which makes it the most stable and consensus-driven. Think of it as "the wisdom of the crowd."

**Steamer** receives 35% of the weight. Steamer is a pure statistical model that projects player performance from historical data and aging curves. It's the most rigorous single-system projection and includes built-in uncertainty estimates (more on those later).

**ZiPS (Dan Szymborski's system)** receives 20% of the weight. ZiPS is an independent statistical model with its own aging curves and regression methods. It often catches things the other two miss, particularly for breakout candidates and aging players.

**Why three?** Using multiple systems reduces the impact of any single system's blind spots. If Steamer is too optimistic about a player's power and ZiPS is too pessimistic, the blend lands closer to the truth than either one alone. Research on projection accuracy consistently shows that blends outperform any individual system.

**Playing time comes from Depth Charts.** Each system projects talent (how good a player is per plate appearance), but playing time (how many plate appearances they'll get) comes from Fangraphs' Depth Charts system, which tracks real lineup decisions, injuries, and roster construction. This keeps playing time estimates grounded in what teams are actually doing, rather than what a statistical model guesses.

---

## 3. From Stats to Standings Gain Points (SGP)

Raw stats (45 HR, 110 RBI) don't directly tell you how valuable a player is to your roto team. A home run and a stolen base aren't worth the same thing; it depends on how tightly packed the AYRL standings are in each category.

**Standings Gain Points (SGP)** answer the question: "How many places in the standings does this player move your team in each category?"

The tool calculates SGP from AYRL's actual standings over the past five seasons (2021-2025). Here's what one SGP is worth in each category, meaning how much of a stat you need to gain one place in the standings:

| Category | One SGP equals... | What that means |
|----------|------------------|----------------|
| HR | ~10 home runs | Moving from 200 to 210 team HR gains you roughly one standings spot |
| R | ~20 runs | Runs are abundant, so each one matters less |
| RBI | ~19 RBI | Similar to runs |
| SB | ~9 stolen bases | Steals are scarcer, so each one is more impactful |
| AVG | Very small | Even a few points of batting average can shift standings |
| W | ~3.5 wins | Pitcher wins are rare and lumpy |
| K | ~42 strikeouts | Strikeouts are plentiful, so each one matters less |
| SV | ~6 saves | Closer-dependent; volatile from year to year |
| ERA | ~0.08 | Tiny fractions of ERA separate standings spots |
| WHIP | ~0.02 | Same; tight packing means small WHIP changes matter a lot |

These denominators are calibrated specifically to AYRL. A league with different teams or scoring would have different SGP values.

**Rate stats (AVG, ERA, WHIP) work differently.** For counting stats like HR or RBI, more is always better and every player's contribution simply adds up. Rate stats are trickier: a player's batting average affects the team average only in proportion to how many plate appearances they get. The tool handles this by computing each player's *marginal contribution* to the team rate, weighted by their playing time. A .300 hitter with 600 PA improves your team average more than a .300 hitter with 200 PA.

---

## 4. From SGP to Dollar Values

Once every player has a total SGP (the sum of their SGP across all 10 categories), the tool converts SGP into dollars through three steps:

**Step 1: Determine replacement level.** In a 12-team league drafting 23-man rosters, 276 players will be drafted. Roughly 168 of those slots go to hitters and 108 to pitchers (based on AYRL's roster structure). The player ranked 168th among hitters is the "replacement level" hitter; the player ranked 108th among pitchers is the "replacement level" pitcher. Replacement level represents the best player you could get for $1 at the end of the draft.

**Step 2: Compute above-replacement SGP.** Each player's value is measured as the gap between their SGP and replacement level. A player with 15 total SGP in a world where replacement level is 2 SGP has 13 above-replacement SGP. Players below replacement level are worth $0 (you'd rather just draft someone else for $1).

**Step 3: Allocate dollars proportionally.** The total auction pool is $3,120 (12 teams x $260). This money is split roughly 67% to hitters ($2,091) and 33% to pitchers ($1,014), reflecting how much more predictable and valuable offensive production is. Each player's share of the pool is proportional to their share of above-replacement SGP.

**A $33 player isn't "worth $33" the way a stock is worth its price.** The dollar value is relative. It means: given the other 275 players being drafted and the total money in the room, this player should cost $33 if everyone bids rationally. If elite players go cheap, the remaining dollars chase fewer remaining stars, and prices inflate. If they go expensive, bargains appear later.

---

## 5. Positional Scarcity

Not all positions are equally deep. A catcher who hits .260 with 20 HR is far rarer than an outfielder with the same stats. The tool applies small multipliers to adjust for this:

| Position | Multiplier | Why |
|----------|-----------|-----|
| **C (Catcher)** | 1.15x | Catchers are scarce and bad. A decent-hitting catcher is worth more than his raw stats suggest because your alternatives are so much worse. |
| **SS (Shortstop)** | 1.05x | Slightly thin; good shortstops are valued a tick above other infielders. |
| **2B (Second Base)** | 1.02x | Very slight premium. |
| **3B (Third Base)** | 1.00x | Average depth. |
| **1B (First Base)** | 0.98x | Deep position; many capable hitters are available. |
| **OF (Outfield)** | 1.00x | Five roster spots means plenty of options. |
| **DH** | 0.95x | DH-only hitters offer no positional flexibility. |

In plain terms: a 15-SGP catcher is more valuable than a 15-SGP outfielder because good catchers are rarer. The scarcity adjustment captures this.

---

## 6. Consensus Grades (The Letter Next to Each Name)

This is where the tool goes beyond standard auction valuation.

**The core insight:** When the three projection systems disagree significantly about an expensive player, that player tends to underperform his projected dollar value. This is backed by backtesting of ATC's data from 2019-2024 across over a thousand hitter-seasons.

The reason is asymmetric risk. A $33 player is already projected near his ceiling. If Steamer says 40 HR and ZiPS says 50 HR, the blend says 45 HR. But the scenarios where ZiPS is right (and the player is worth $38) are outnumbered by the scenarios where Steamer is right (and the player is worth $28). For expensive players, disagreement among the experts mostly creates downside.

For cheap players ($0-5), this doesn't apply. A $2 player can't fall below $0 (that's just replacement level), but the upside from disagreement is real. So the tool only discounts expensive players where the experts disagree.

**How it works, step by step:**

1. **Signal 1: Cross-system disagreement.** For each of the five roto categories (HR, R, RBI, SB, AVG for hitters; W, K, SV, ERA, WHIP for pitchers), the tool measures how much ATC, Steamer, and ZiPS disagree with each other, expressed in SGP units. Then it averages across categories and ranks every player from "most consensus" to "least consensus."

2. **Signal 2: Steamer's own uncertainty.** Steamer publishes a prediction interval for each player (a range from the 10th percentile outcome to the 90th percentile outcome). A wider range means more inherent uncertainty, even if all three systems agree on the midpoint. This signal is ranked the same way.

3. **Composite score.** 60% Signal 1 + 40% Signal 2. Players covered by only one system get a small penalty (since we can't measure cross-system disagreement for them).

4. **Tier-dependent discount.** The discount is largest for expensive players (up to about 12% of dollar value for $25+ players with the worst consensus) and zero for cheap players ($0-5). The discount scales gradually between those extremes.

**The grades:**

| Grade | Meaning |
|-------|---------|
| **A** | **Systems agree on this player. You're getting what you pay for.** |
| **B** | **Modest disagreement. Fair price, normal risk.** |
| **C** | **Notable disagreement. Price may be slightly generous.** |
| **D** | **Systems meaningfully disagree. Price carries real downside risk.** |

**The + suffix** tells you which direction the doubt leans. When one projection system is notably more optimistic than the others (pulling the blended average upward), the player gets a `+`. This means the dollar value already includes some optimism that the other systems don't fully share.

| Grade | Meaning |
|-------|---------|
| **A+** | **Systems agree, and the outlier system sees more upside.** |
| **B+** | **Modest disagreement, but the optimistic case is plausible.** |
| **C+** | **Notable disagreement, but one system sees a breakout.** |
| **D+** | **Wide disagreement, but someone sees something the others don't.** |

**The simple mental model: the letter is how much you should trust the dollar amount. The + tells you which direction the doubt leans.**

---

## 7. What We Deliberately Left Out of the Dollar Value

**Injury risk** is displayed in the tool but not baked into the dollar value. This is intentional.

The projection systems (ATC, Steamer, ZiPS) already account for injury history when they project a player's stats. A player with a history of IL stints already has a lower PA projection, which means lower counting stats, which means a lower dollar value. If we applied our own injury discount on top of that, we'd be penalizing the same risk twice.

**PA confidence** (how sure we are about a player's projected playing time) is also displayed but not factored into the dollar value, for the same reason. The Depth Charts playing-time estimates already reflect roster competition, minor league options, and platoon situations.

**Why volatility (the consensus grades) IS included:** Cross-system disagreement is genuinely new information. The individual projection systems don't know what the other systems think. When Steamer projects 40 HR and ZiPS projects 50 HR, neither system "knows" about that gap. By measuring the disagreement and applying a modest discount for expensive uncertain players, we're adding a signal that the projections themselves can't capture.

---

## 8. Market Value, Forecast Value, and Inflation

The tool shows three dollar columns:

**$Val (Dollar Value):** What the player is *worth* to your team. This is the theoretical SGP-based valuation incorporating scarcity and the volatility adjustment. Think of this as the fair price in a perfectly rational auction.

**Mkt $ (Market Value):** What the broader fantasy market thinks this player is worth, expressed in AYRL auction dollars. This is derived from NFBC (National Fantasy Baseball Championship) Average Draft Position data, which aggregates the revealed preferences of 1,400+ high-stakes drafts where participants have real money on the line.

The conversion works in two steps. First, the tool takes the market's ranking of players (NFBC ADP order) as given. Second, it distributes AYRL's specific auction budget ($260 per team, 67/33 hitting/pitching split, 14 hitter and 9 pitcher roster spots) across that ranking using a log-inverse transformation that produces the convex, top-heavy dollar distribution that matches real auction behavior. The result is: "if the entire NFBC consensus walked into an AYRL draft, here's what each player would cost."

This is genuinely different information from $Val. The AYRL model may value a player at $30 because of league-specific SGP denominators and scarcity multipliers, while the market consensus (aggregated from hundreds of serious drafters) prices him at $40. That gap is worth knowing. If $Val is higher than Mkt $, the AYRL model sees something the market doesn't (or AYRL's scoring rewards it more). If Mkt $ is higher, the market consensus values the player more aggressively than the model.

For two-way players like Ohtani, NFBC drafts them as a single combined entity. AYRL treats them as two separate players (hitter and pitcher) who can be owned by different teams. The tool handles this by splitting the combined ADP using the 67/33 hitting/pitching budget ratio, producing separate market prices for each half that are lower than the combined ADP alone would imply.

When NFBC ADP data is unavailable (early offseason, before drafts begin), the tool falls back to a generic-market SGP calculation using consensus denominators.

**$Fcst (Forecast Value):** What the player is likely to *cost* at the AYRL auction, based on how past AYRL drafts have actually priced players relative to their model values. This is calibrated from historical AYRL draft data (currently 2025, with more years added automatically as they become available).

The calibration reveals that AYRL owners consistently pay more than model value for hitters (the league is aggressive on position players) and compress the range for pitchers (underpaying for aces relative to their SGP value while overpaying for back-end arms). The forecast also captures a "floor effect": $1-5 model values rarely go for $1-5 in a live auction with experienced owners, because everyone bids up the cheap players.

The gap between $Val and $Fcst is where edges live:
- **$Val > $Fcst:** The league undervalues this player. You can win the bid below fair value.
- **$Val < $Fcst:** The league overpays for this player. Let someone else have them, or bid only if you are filling a specific need.

As the draft progresses, $Fcst adjusts in real time for inflation. If the room has been overpaying overall, remaining money chases fewer players and $Fcst rises. If the room has been getting bargains, $Fcst drops. The inflation percentage is displayed in the toolbar.

**How the calibration works (technical):** The tool loads all historical draft CSVs (`data/draft_log/draft_YYYY.csv`), matches players to their model dollar values by name, and fits separate linear regressions for hitters and pitchers: `forecast = slope * dollar_value + intercept`. With one year of data (2025, ~130 matched players), the fit captures the league's aggregate pricing tendencies. As more draft years accumulate, the calibration becomes more precise. The forecast is floored at $1 (minimum bid) and capped at $260 (budget limit).

---

## 9. How to Use This on Draft Day

**Before the draft starts:** Sort by $Val. The list represents your ranking of every draftable player, with the most valuable at the top. Study the grade column. Notice which of your target players are A-grade (safe bets) and which are C or D (risky at their projected price). Compare $Val to $Fcst to identify where the league's pricing tendencies create edges. Also compare $Val to Mkt$: when the AYRL model and 1,400 high-stakes drafters disagree on a player's worth, that tension is worth understanding before the auction starts.

**During the draft:**

- **$Val is what they're worth; $Fcst is what they'll cost.** Use $Val to decide *whether* to bid. Use $Fcst to anticipate *when to stop*. If you can win a player for less than $Val, you are getting a bargain regardless of what $Fcst says.
- **$Val > $Fcst players** are where the edge is. The league historically underprices these players. Bid confidently up to $Val knowing the room will likely let you win below fair value.
- **$Val < $Fcst players** are traps. The league historically overpays for these players. Let someone else win the bidding war, or bid only if you have a specific roster need that outweighs the overpay.
- **A-grade players:** Bid confidently up to $Fcst. The systems agree on these players, so the price is well-grounded.
- **B-grade players:** Normal risk. Bid up to $Fcst but don't stretch much beyond it.
- **C-grade players:** The price might be slightly generous. If someone else wants to push past $Fcst, let them.
- **D-grade players:** Real downside risk. Consider letting someone else overpay. If the room is cold on a D-grade player and you can get them below $Fcst, the discount may justify the uncertainty.
- **The + suffix:** When you see a +, one system sees more upside than the others. For A+ or B+ players, this is mildly encouraging. For C+ or D+ players, be cautious: the dollar value is partly built on one system's optimistic outlier.

**Late in the draft:** Inflation matters most at the end. $Fcst adjusts in real time as the room's spending patterns shift. If the room has been overpaying all day, $1-5 players in the final rounds become real bargains. Watch the inflation percentage in the toolbar.

---

## Technical Notes

*For the stats-literate reader who wants the specifics.*

**Blending mechanics:** Each system is merged onto a common player universe (union of all player IDs across systems). Weighted averages use the specified weights (ATC 45%, Steamer 35%, ZiPS 20%), renormalized for each player based on which systems cover them. A player appearing only in Steamer and ZiPS gets weights renormalized to 35/(35+20) and 20/(35+20).

**SGP calibration:** Denominators are derived from pairwise differences between adjacent final standings positions across all 10 categories, using AYRL standings from 2021-2025. Stored in `data/league_history/sgp_denominators.json`. Rate baselines (league-average AVG, ERA, WHIP) are computed from the top-N projected players by PA/IP.

**Replacement level:** Determined by the Nth-ranked player in each pool, where N equals the number of roster spots allocated to that pool. Currently 168 hitter slots and 108 pitcher slots (12 teams x 14 hitters and 9 pitchers per roster).

**Volatility composite formula:**
- Signal 1: For each roto category, the standard deviation of that category's value across the three projection systems, divided by the SGP denominator. This converts to "SGP units of disagreement." Averaged across 5 categories, then percentile-ranked within the pool.
- Signal 2: Steamer's q90 minus q10 prediction interval width, percentile-ranked within the pool. Missing values filled at the 50th percentile (neutral).
- Composite: 0.60 * Signal 1 percentile + 0.40 * Signal 2 percentile. Coverage penalty: +0.15 for 1-system players, +0.05 for 2-system players.
- Discount: `tier_mult * composite * 0.12 * dollar_value`, where tier_mult ramps from 0 (for $0-5 players) linearly to 1.0 (for $25+ players). Maximum effective discount is roughly 12% of dollar value for the most volatile elite players.

**Grade thresholds:** Quartile-based on the composite score. A = bottom 25% (most consensus), D = top 25% (least consensus). The + flag fires when ATC's InterSK (inter-system skewness) exceeds 0.8, indicating one projection system is notably more optimistic than the others.

**Forecast calibration:** Historical draft CSVs (`data/draft_log/draft_YYYY.csv`) are matched to current model values by normalized player name and side (batting/pitching). Separate OLS linear fits per side: `forecast = slope * dollar_value + intercept`. Players with model value $0 are excluded from the fit (their draft prices reflect factors outside the model, like name recognition). Minimum 15 matched players per side required; otherwise falls back to identity (forecast = dollar_value). 2025 calibration (127 matched, model > $0): hitters slope=1.12, intercept=2.6, R²=0.69; pitchers slope=0.78, intercept=4.8, R²=0.50. During the live draft, $Fcst is further multiplied by the inflation factor (remaining dollars / remaining projected value), so it adjusts in real time.

**Current pool:** 1,035 players (438 hitters, 597 pitchers). $3,103 total (67% hitters, 33% pitchers). Grade distribution: A: 209, B: 311, C: 303, D: 212. Players with + flag (positive skew): 161.

**Market value conversion:** NFBC ADP data aggregated from ~1,400 high-stakes drafts, fetched daily from nfc.shgn.com via POST to the /adp.data.php endpoint. Currently matching 811 of 981 projected players (83%) to NFBC ADP rankings. Unmatched players (mostly deep prospects) receive synthetic ADP values ranked by their SGP, placing them after all matched players in the pool. The dollar conversion uses a log-inverse formula: `value_score = log(replacement_ADP / player_ADP)`, clipped at zero. This produces a convex, top-heavy distribution (ADP #1 gets ~5.4 value points, ADP #50 gets ~1.6) that matches the shape of real auction pricing. Dollars are allocated proportionally: `mkt_dollar = $1 + (value_score / total_value_scores) * discretionary_pool`. Duplicate player names in the NFBC data (e.g., two "Julio Rodriguez" entries) are resolved by keeping the best (lowest) ADP.

**Two-way player handling:** Players who appear in both the hitting and pitching pools (e.g., Ohtani) have a single combined NFBC ADP. The tool splits their ADP using the standard 67/33 hitting/pitching budget ratio: the hitter row receives ADP / 0.67 and the pitcher row receives ADP / 0.33. This produces separate market prices for each half that are lower than the combined ADP would imply, reflecting that neither half alone would draft as high as the combined player.

---

# Part II: The In-Season Move Evaluator

Once the draft is over, the game shifts. AYRL uses a blind-bid FAAB system (Free Agent Acquisition Budget) for in-season pickups: each team starts with 100 units, places secret bids on available players, and the highest bidder wins. Ties go to the team with worse standings. You also pay flat fees for drops ($25 before September 1, $10 after), IL moves ($5), and trades ($5 per player to the team sending more players).

The Move Evaluator helps you answer three questions about any proposed roster change:

1. **How much SGP does this move gain or lose for my team?** (the same SGP framework from the draft tool, applied to your specific roster)
2. **Is my bid the right price?** (comparing what you are bidding against what the player is worth in unit value)
3. **Who else is likely bidding, and how much?** (opponent bid prediction)

---

## 10. Move Types

The evaluator handles three kinds of moves:

**Pickup (Add/Drop):** You bid on a free agent and drop an existing player. The tool computes the SGP difference between the incoming and outgoing players across all 10 categories, so you can see exactly where your team improves and where it loses ground. The bid cost is compared against the incoming player's unit value to determine whether you are getting a bargain, paying fair price, or overpaying.

**Drop only:** You release a player without acquiring anyone. The tool shows how much SGP you lose in each category. This is useful when clearing roster space before a trade or making room for an IL return.

**Trade:** You send one or more players and receive one or more players from another team. The tool evaluates both sides of the deal, showing total SGP and unit value for what you send versus what you receive. It also computes the net standings impact, so you can see whether the trade moves you up or down in each category.

---

## 11. How the SGP Delta Works for Moves

When you swap Player A (dropping) for Player B (picking up), the evaluator does the following:

1. **Looks up or computes the blended projection for each player** using the same ATC/Steamer/ZiPS blend and Depth Charts playing time from the draft tool.
2. **Adjusts for injury risk.** If Player B has elevated injury risk (see Section 13), the tool scales down the counting stats proportionally. A player projected for 600 PA with a "High" injury risk score might be evaluated as if they will get roughly 470 PA.
3. **Computes SGP for each player** using the same AYRL-calibrated denominators.
4. **Subtracts.** The SGP delta in each category is Player B's SGP minus Player A's SGP. Positive numbers mean your team gets better in that category; negative numbers mean worse.
5. **Computes the net standings impact** by overlaying the stat changes onto AYRL's actual standings snapshot. If Trade Winds is currently 7th in stolen bases and the incoming player adds 3 more SGP in SB, the tool checks whether that would move you to 6th or 5th based on the actual gaps between teams.

For **rate stats (AVG, ERA, WHIP)**, the standings impact is computed as a weighted-average shift: the tool estimates how adding or removing a player's plate appearances or innings pitched at their projected rate changes your team's overall rate, then re-ranks you against the league. These estimates are flagged as approximate because the exact impact depends on your team's total PA and IP, which shifts throughout the season.

---

## 12. Unit Value and EV (Expected Value)

**Unit value** is the in-season equivalent of the draft dollar value. It answers: "What is this player worth in FAAB units?" The calculation uses the same SGP framework, but calibrated to the 100-unit FAAB budget rather than the $260 draft budget.

**EV (Expected Value)** is the net gain or loss from the entire move, accounting for what you add, what you lose, and what you spend:

- **EV = (Unit Value of Player In) - (Unit Value of Player Out) - (Your Bid)**
- Positive EV means the move makes your team better after accounting for the drop and the cost
- Negative EV means the cost and/or the player you're dropping outweigh what you're gaining
- The tool labels this as "Positive EV" (> 3 units surplus), "Fair value" (within 3 units), or "Negative EV" (> 3 units overpay)

This three-part formula matters because the player you drop has value too. If you pick up a 15-unit player, drop a 6-unit player, and bid 4 units, your EV is 15 - 6 - 4 = +5. The same 15-unit pickup looks worse if you're dropping a 12-unit player: 15 - 12 - 4 = -1. The tool is not saying "never make a negative EV bid"; sometimes you need a specific player to fill a roster hole. The EV number lets you make that decision with open eyes.

---

## 13. Injury Risk Model

The draft tool displays injury risk but does not bake it into the dollar value (because the projection systems already account for injury history in their PA estimates). The Move Evaluator goes further: it uses injury risk to adjust the SGP calculation for mid-season decisions, where a player's likelihood of missing time matters more immediately.

**How the model works:**

The injury risk model is a GradientBoosting machine learning model trained on baseball injury epidemiology patterns. It takes nine features as input:

| Feature | What It Captures |
|---------|-----------------|
| IL stints | Number of recent Injured List stints (capped at 6) |
| Recent IL | Whether the player had an IL stint in the past 12 months |
| Position risk | Position-specific injury rates (catchers highest, middle infielders lowest) |
| Age factor | Older players carry more soft-tissue injury risk (scales up after age 25) |
| Workload | Projected PA or IP, normalized (high-workload SPs carry fatigue risk) |
| Is SP | Starting pitchers face specific workload-driven injury patterns |
| Is catcher | Catchers face repetitive-stress and collision injuries |
| Stints x workload | Interaction: repeat-injury players with high workloads compound risk |
| Stints x age | Interaction: older players with injury history are particularly fragile |

The model outputs a score from 0 to 10:

| Score | Label | What It Means |
|-------|-------|--------------|
| 0-2 | Low | Healthy track record, low-risk profile |
| 3-4 | Moderate | Some history or risk factors, but manageable |
| 5-6 | Elevated | Multiple risk factors; expect some missed time |
| 7-8 | High | Significant injury history or profile; likely IL stint |
| 9-10 | Severe | Multi-stint history with high workload and advanced age |

**How injury risk feeds into the move evaluation:** For each player, the injury risk score determines a playing-time discount. A player with "High" risk (score 7-8) has their projected PA or IP reduced by roughly 22%, which reduces their counting stat projections proportionally. This means the SGP delta reflects a realistic expectation of actual production rather than best-case full-season numbers.

---

## 14. Playing Time Confidence

Beyond injury risk, the tool also assesses how confident we are in a player's projected playing time. A player might be healthy but still lose PA to a platoon split, minor league option, or roster crunch.

**For hitters**, the confidence score considers:
- Projected PA level (550+ PA = everyday player; under 350 = bench/platoon risk)
- Batting order position (hitting 1st-3rd means everyday at-bats; 7th-9th suggests platoon risk)
- Gap between Depth Charts PA and blended projection PA (a large gap signals playing-time uncertainty)
- Injury risk discount (applied to PA)
- Catcher rest patterns (catchers accumulate roughly 93% of projected PA due to rest days)

**For pitchers**, the confidence score considers:
- IP level and role (180+ IP = full-season starter; under 45 IP for a reliever = fringe)
- Starter vs. reliever confirmation (GS/G ratio)
- Depth Charts IP vs. blended IP gap
- Injury risk discount (applied to IP)
- Reliever volatility (saves and holds roles shift mid-season)

The result is a confidence tier:

| Tier | Score Range | What It Means |
|------|-----------|--------------|
| High | 72-100 | Everyday player with stable role |
| Moderate | 52-71 | Regular starter with some risk factors |
| Low | 35-51 | Part-time, platoon, or rotation-bubble player |
| Speculative | 0-34 | Bench player, injured, or uncertain role |

---

## 15. Opponent Bid Prediction

This is the most experimental feature. When you are considering a pickup, it helps to know who else might bid and how aggressively.

**The data source:** The model learns from AYRL's actual transaction history on CBS Sports. Each "Add" transaction (team X signed player Y for Z units) becomes a training example. The model currently trains on 2025 data (198 Add transactions).

**The model:** A GradientBoosting regressor predicts how many units a given team would bid on a given player. The features it uses:

| Feature | What It Captures |
|---------|-----------------|
| Budget fraction | How much of the team's 100-unit budget remains (teams with more left bid higher) |
| ADP score | The player's NFBC draft position (lower ADP = more desirable player = higher bids) |
| Ownership % | What percentage of high-stakes league teams roster this player (proxy for market consensus) |
| Position tier | Coarse position bucket (C, MI, CI, OF, SP, RP) |
| Is closer | Whether the player is a closer (closers command premium bids) |
| Season timing | Month and week of season (bids escalate as playoffs approach) |
| Team identity | Per-team tendencies (some AYRL teams consistently bid more aggressively) |

**Heuristic fallback:** When insufficient training data exists (fewer than 30 transactions), the model falls back to a simple rule: predict 40% of the player's unit value, capped at the team's remaining budget. This keeps the predictions reasonable even before the model has learned.

**How the output appears:** For each opponent team, the evaluator shows whether they are likely to bid (predicted bid >= 3 units and enough budget remaining) and an estimated bid amount. The most competitive threats sort to the top.

---

## 16. Opponent Roster Weakness Profiles

To understand *why* a team might bid on a particular player, the evaluator also profiles each opponent's roster strengths and weaknesses.

**How it works:** The tool scrapes each AYRL team's current roster from CBS Sports (or reconstructs it from saved transaction history when offline). For each rostered player, it looks up their blended projection and computes their contribution in each SGP category. Then it ranks the team against the rest of the league in each category.

A team that ranks in the bottom third of the league in a category is flagged as "weak" in that category. When the evaluator assesses opponent impact, it surfaces this information: "Team X: weak in SB, HR (rank 10, 8)." This tells you that Team X has a strong incentive to bid on a player who contributes stolen bases or home runs.

---

## 17. Standings Impact

For every move, the tool shows how your standings position would shift in each affected category. This is different from the raw SGP delta: the standings impact tells you whether those SGP gains actually translate into standings points.

**Example:** You might gain +2.5 SGP in home runs from a pickup. If Trade Winds is currently 3rd in HR and the team in 2nd place is only 8 HR ahead, that +2.5 SGP (roughly 25 HR) is enough to move you up a spot, gaining 1 standings point. But if you are 3rd in HR and the team in 2nd place is 50 HR ahead, the same +2.5 SGP gain changes nothing in the standings.

The tool computes this by:
1. Loading the most recent AYRL standings snapshot
2. Finding Trade Winds' current rank and the gaps to adjacent teams in each category
3. Applying the stat deltas from the move (adding the incoming player's stats, subtracting the outgoing player's stats)
4. Re-ranking to determine the new position
5. Summing the standings point changes across all categories

For rate stats, the re-ranking accounts for the weighted-average nature of AVG, ERA, and WHIP (see Section 11). These impacts are flagged as approximate.

**For trades**, the tool handles both sides: the stats you lose from players going out and the stats you gain from players coming in. It computes the net effect by removing the outgoing contribution from your team totals and adding the incoming contribution, then re-ranks.

---

## 18. How to Use the Move Evaluator

**For pickups (FAAB bids):**
1. Enter the player you want to pick up and the player you would drop.
2. Look at the SGP delta: are you gaining more than you lose?
3. Check the EV: is your bid below the player's unit value? If so, you are getting a bargain.
4. Review the injury risk and PT confidence: a player with "Elevated" injury risk and "Low" PT confidence may not deliver the projected stats.
5. Check the opponent impact: how many teams are likely bidding, and how much? If three teams are predicted to bid 15+ units, a 10-unit bid may not win.
6. Look at the standings impact: does this move actually gain you standings points where you need them, or does it pile stats onto a category where you are already strong?

**For trades:**
1. Enter the players going each direction.
2. Compare total SGP and unit value for both sides.
3. Look at the net standings impact: a trade that gains you 5 SGP but in categories where you are already first might not help as much as a trade that gains 2 SGP in categories where you are fighting for position.

**General principles:**
- Positive EV is good, but context matters. A +10 EV pickup in home runs does not help if you are already 1st in HR by a wide margin.
- Injury risk and PT confidence are not baked into the unit value (to avoid double-counting with the projection systems). Use them as qualitative adjustments on top of the numbers.
- The opponent bid predictions become more accurate as more transaction history accumulates. Early in the season, treat them as rough guides.

---

## Technical Notes (Move Evaluator)

*For the stats-literate reader.*

**Injury model architecture:** GradientBoosting regressor (sklearn) with StandardScaler preprocessing. 200 estimators, max depth 4, learning rate 0.08, subsample 0.8. Trained on 3,000 synthetic profiles derived from baseball injury epidemiology (Posner et al., AJSM; Conte et al.). Position risk tiers: C=5, SP=4, RP/1B/DH=3, LF/RF/3B/OF=2, SS/2B/CF=1. The model is persisted to `models/injury_risk_model.pkl` and auto-trains on first load.

**PA/IP injury discount schedule:** Risk 0-2: 1.00x (no discount). Risk 3-4: 0.95x. Risk 5-6: 0.88x. Risk 7-8: 0.78x. Risk 9-10: 0.65x. Applied to counting stats only; rate stats (AVG, ERA, WHIP) are not scaled.

**PA confidence scoring:** Hitter baseline = 50. Everyday (550+ PA): +20. Regular (450+): +10. Part-time (350+): +0. Bench (<350): -15. High lineup slot (1-3): +10. Low slot (7-9): -10 + PA discount (0.75-0.85x). Injury discount penalty: -(1 - discount) * 60 pts. Catcher rest: 0.93x PA. Tier thresholds: High >= 72, Moderate >= 52, Low >= 35, Speculative < 35.

**Bid model architecture:** GradientBoosting regressor (sklearn). 200 estimators, max depth 4, learning rate 0.08, subsample 0.8, min_samples_leaf 3. Trained on historical CBS transaction data (198 rows from 2025; CV MAE: 7.26 units). Feature engineering: budget_fraction (units_remaining/100), adp_score (inverted ADP 1-300), ownership_pct, position tier one-hot, closer flag, month/week normalization, per-team one-hot encoding. Heuristic fallback (when <30 training rows): 40% of unit value, capped at remaining budget.

**Standings impact computation:** Counting stats use direct addition/subtraction and re-sort. Rate stats use weighted-average marginal contribution: new_team_rate = (team_rate * team_denominator + player_rate * player_denominator) / (team_denominator + player_denominator), where denominator is PA for AVG or IP for ERA/WHIP. Default team mid-season estimates: 4,200 PA, 900 IP. Trade stat deltas are computed as two-step weighted averages: first remove the outgoing player's contribution, then add the incoming player's contribution, solving for an effective (rate, denominator) pair that correctly models the net shift.

**Team profiling:** Each opponent's roster is aggregated to total SGP per category via `compute_player_sgp()`. Teams ranking in the bottom third (rank > n_teams * 2/3) are flagged weak. Profiles are cached to `data/rosters/profiles_{year}.json` and auto-invalidated when newer roster data arrives.

---

## 19. Closer Monkey Intelligence

The tool integrates live data from Closer Monkey (closermonkey.com), a widely respected source for closer role information updated weekly. This data feeds into both the Draft Tracker and the in-season Move Evaluator.

**What the scraper collects:**

- **Depth charts:** For each AYRL-eligible MLB team, the current closer, 1st-in-line (the reliever who would inherit the role if the closer is injured or loses the job), and 2nd-in-line. Teams running a closer-by-committee situation are flagged.
- **Rankings:** A ranked list of the top ~50 relievers for saves, plus "sleeper" candidates and "IL stash" relievers (injured closers worth monitoring for their return).

**How it affects valuations:**

Closer role intelligence adds an adjustment to a pitcher's unit value. This adjustment captures information that static projections miss: role security, handcuff upside, and committee risk.

| Situation | Adjustment | Why |
|-----------|-----------|-----|
| Closer, ranked top 5 | +2.0 units | Role is locked down; saves projection is highly reliable |
| Closer, ranked 6-10 | +1.5 units | Strong role, slight uncertainty |
| Closer, ranked 11-20 | +1.0 units | Established closer with some risk |
| Closer, committee | -1.5 units | Shared role; projected saves are less secure |
| 1st in Line (CL2) | +2.0 units | Handcuff upside: probability of inheriting 20-30 saves if closer goes down |
| 2nd in Line (CL3) | +0.5 units | Smaller handcuff upside (further from the role) |
| IL Stash | +1.0 units | Injured closer who could return to the role mid-season |
| Sleeper | +0.5 units | Speculative saves upside in a developing situation |

The adjustment is additive to unit value, not a projection modifier. The raw SGP remains tied to the projection systems; the closer role premium or discount is applied separately so it's transparent in the output (displayed as "[+2.0 units adj.]" in the evaluation summary).

**Committee vs. set-up distinction:** A "CL2" (1st in line) without a committee flag means the current closer has the job locked down, and this reliever is the clear next man up if injury strikes. A "CL*" (committee closer) means saves are being split; the projection's saves number is less secure. This distinction matters significantly for in-season FAAB: a CL2 on a team with a fragile closer is worth monitoring closely.

**AYRL team filtering:** All closer data is filtered to the 22 AYRL-eligible MLB teams. Closers on excluded teams (Angels, Cardinals, Guardians, Rockies, Nationals, Marlins, White Sox, Rangers) are removed from the index entirely, since those players cannot contribute AYRL value.

**Draft Tracker display:** The "Role" column shows abbreviated closer status: CL (closer), CL2 (1st in line), CL3 (2nd in line), SLP (sleeper), ILS (IL stash), or #N (ranked Nth overall). An asterisk suffix (e.g., CL*) indicates a committee situation. This appears alongside IL indicators so you can see at a glance whether a reliever has role security.

**Data freshness:** Closer Monkey data is cached locally with a 12-hour TTL. The scraper discovers the latest article URLs from the homepage (articles follow a date-based URL pattern) and re-fetches when the cache expires or when you click "Refresh Projections" in the Draft Tracker.

---

## 20. Live Draft Forecast Recalibration

During the live auction, the Draft Tracker adjusts its price forecasts based on how the room is actually bidding, not just historical patterns.

**The problem:** Pre-draft forecasts are calibrated from past AYRL drafts, but every draft room behaves differently. If this year's room is aggressive on pitching, the historical calibration (which may have seen conservative pitching pricing) will underforecast pitcher prices.

**The solution:** After a minimum of 15 picks, the tracker fits a live linear regression on the actual draft picks: model dollar value vs. actual draft price. This is done separately for hitters and pitchers (each requiring at least 8 picks on its side).

**How the blending works:** The live calibration is blended with the historical forecast, with the live signal gaining weight as more picks accumulate:

| Picks | Live Weight | Historical Weight |
|-------|------------|------------------|
| 15 | 30% | 70% |
| 50 | 65% | 35% |
| 100+ | 80% | 20% |

The historical forecast is never fully abandoned because the live sample may be skewed by a few unusual picks. The blend ensures that early noise doesn't whipsaw the forecasts, while a deep sample (100+ picks) gives the live data the dominant voice.

**Inflation interaction:** Both the historical and live components are multiplied by the inflation factor before blending. So if the room has been overpaying (inflation > 1.0), the forecast rises for all remaining players, and the live recalibration further adjusts the slope to reflect the room's specific pricing tendencies.

The status bar shows "Live recal. (N picks)" when live calibration is active, or "Live in N picks" when waiting for enough data. During practice drafts (before going live), the `reset()` function clears all picks, which also resets the live calibration.

---

## 21. IL Status Indicators

Both the Draft Tracker and the in-season dashboard show which players are currently on the Injured List.

**Data source:** The MLB Stats API transactions endpoint, filtered for "placed on injured list" descriptions from the current season. This captures 10-day, 15-day, and 60-day IL placements.

**In the Draft Tracker:** The "Role" column shows "IL" for players currently on the IL. If a player is also a closer (e.g., an injured closer), both indicators appear: "IL CL" or "IL ILS". IL players are displayed in red text.

**In the Move Evaluator:** IL status feeds into the injury risk model as the "recent_il" feature, and the playing-time confidence model applies the appropriate PA/IP discount.

**Cache:** IL data is cached to a local file and reused until a manual refresh is triggered. The Draft Tracker re-fetches IL data from the MLB API when you click "Refresh Projections" or when the Data Refresh tab runs a stats update.

---

## 22. AYRL-Eligible Team Filtering

The tool restricts all player pools to the 22 MLB teams whose players are eligible for the AYRL league. For 2026, the excluded teams are: Angels (LAA), Cardinals (STL), Guardians (CLE), Rockies (COL), Nationals (WSN), Marlins (MIA), White Sox (CHW), and Rangers (TEX).

**Where filtering is applied:**

1. **Projection pool:** When computing unit values, players on excluded teams are removed before determining replacement level. This is critical: using all 30 teams inflates the replacement-level SGP threshold, which suppresses the unit values of borderline starters.

2. **Draft pool:** The Best Available table in the Draft Tracker only shows players from eligible teams.

3. **Closer data:** Closer Monkey depth charts and rankings are filtered to eligible teams only. A closer on the Angels or Cardinals is irrelevant to AYRL.

4. **CBS roster scraping:** When building team profiles for opponent weakness analysis, the tool only processes eligible-team players on each AYRL roster.

**Configuration:** Eligible teams are defined in `league_config.py` with per-year configs (the eligible set can change when bylaws are updated). The 2026 config is confirmed from Section 4 of the 2026 AYRL Clean Bylaws.

---

## Roadmap: 2027 Draft Tracker

### Cross-market category arbitrage (FAAB vs. Draft pricing)

**Status:** Data collection wired in for 2026 season. Build the model after the 2026 season ends.

**The idea:** The draft and the FAAB wire are two separate auctions for the same underlying stats. If saves are cheap at the draft but FAAB owners spend heavily chasing closers all season, the draft is underpricing saves. The gap reveals category-level market inefficiency.

**Data collection (active now):** Every FAAB pickup evaluated through the move evaluator logs its per-category SGP decomposition alongside the bid amount to `data/league_history/faab_sgp_log.jsonl`. Each entry records: date, player, side, bid, unit_value, total_sgp, and individual category SGP values (sgp_hr, sgp_r, sgp_rbi, sgp_sb, sgp_avg, sgp_w, sgp_k, sgp_sv, sgp_era, sgp_whip).

**2027 build plan:**
1. Load the full 2026 `faab_sgp_log.jsonl` and compute the implied FAAB price per SGP point by category (bid / sgp_cat for the dominant category in each pickup)
2. Compare to the draft's implied price per SGP point by category (from `draft_2026.csv` matched to model values)
3. Categories where FAAB price >> draft price are being undervalued at the draft; categories where FAAB price << draft price are being overvalued
4. Feed this ratio back into `draft_values.py` as a category-level scarcity adjustment on top of the existing SGP framework
5. The adjustment nudges dollar values: if FAAB data says saves are expensive in-season, the 2027 draft model should value closers higher

**Module:** `market_efficiency.py` (not yet created)

### Other planned improvements
- Historical draft price calibration with 2+ years of data (2025 + 2026)
- Prospect FV-to-stat curve for minor leaguers (`prospect.py`, listed in README but not built)
- Roster-need features in opponent bid model (per-team SGP category deficits)
- Closer/IL news features in bid model (closer role status, IL status at time of bid)
