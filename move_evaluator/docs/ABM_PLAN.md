# Agent-Based Simulation Plan (Trade Winds ABM)

Drafted July 4, 2026. Status: PLAN ONLY, nothing built. Prerequisite context: the
Monte Carlo forecast (season_forecast.py) already simulates stat outcomes with
projection uncertainty, outcome luck, and injury draws, but holds all twelve
rosters frozen. This plan extends it so the *teams* act: opponents scan the
wire, bid FAAB, and eventually trade, and Trade Winds responds.

---

## 1. Questions the ABM should answer

1. **Adversarial win probability.** P(1st) when the other eleven teams actively
   improve, not just when the world holds still. Expected to be lower than the
   static number, because trailing teams rationally seek variance and their
   gambles sometimes hit.
2. **Policy evaluation for Trade Winds.** Given a menu of strategies for us
   (hoard FAAB vs spend early, variance-min vs accumulation, category focus),
   which wins most often against a fixed opponent world? This is "optimal
   within the policy class," not a true game-theoretic optimum.
3. **Robust strategy selection.** Which of our strategies performs acceptably
   across MANY plausible opponent worlds (aggressive league, passive league,
   trade-happy league), rather than best against one assumed world? Same
   logic as robust decision making in policy analysis: optimize for regret
   across scenarios, not expected value under one model.
4. **Threat analysis.** Which single opponent move hurts our P(1st) most this
   week? Produces a concrete preemption list: players worth outbidding even
   at negative standalone EV.
5. **FAAB option value.** What is a unit of budget worth in week 15 vs week 22?
   The sim prices the option value of waiting, which no static evaluator can.
6. **Trade market mapping.** Which trades would a rational opponent accept,
   and what does the resulting market do to our cushion?

## 2. What already exists to reuse

| Need | Existing module |
|---|---|
| Score any hypothetical roster's roto points | `standings_points.py` (marginal_points, anchored baselines) |
| Opponent needs and weaknesses | `team_profile.py`, `strategy.category_leverage` |
| FAAB market prices | `clearing_price.py` quantiles + `bid_model.predict_all_teams_detailed` |
| Free-agent pool with values | `strategy.scan_free_agents`, `sgp_engine.compute_all_unit_values` |
| Outcome noise + injuries | `season_forecast.simulate_forecast_standings` (luck variance, injury draws, mean anchoring) |
| Historical behavior to calibrate bots | `data/league_history/transactions_2021-2026.json` (1,200+ real adds with bids) |
| Weekly cadence and budget rules | league_config, bylaws (100-unit blind FAAB, Monday batch) |

The heavy lifting is genuinely done; the ABM is mostly a loop and a policy
interface around existing pieces.

## 3. Architecture

### 3.1 Core objects

```
SimState:
    week            (current sim week, Monday ticks to season end)
    rosters         {team: [player]}         # mutable
    budgets         {team: units_remaining}  # mutable
    banked          {team: {cat: total}}     # accrues as sim weeks resolve
    wire            [player]                 # FA pool, depletes and refills
    rng             seeded generator

BotPolicy (interface):
    propose_bids(state, team)  -> [(player, bid)]
    respond_to_trade(state, team, offer) -> accept/reject      # phase 3
    propose_trades(state, team) -> [offer]                     # phase 3
```

### 3.2 The weekly tick

1. **Stat accrual.** Sample one week of production for every rostered player
   from the existing noise model (luck + projection uncertainty + injury
   hazard scaled to one week). Injured players miss sampled time; IL moves
   free roster slots.
2. **Wire refresh.** Injured/underperforming drops return to the pool;
   a small stochastic stream of call-ups enters (rate calibrated to the
   2021-2026 transaction history; value drawn from the historical call-up
   value distribution).
3. **Bidding round.** Every bot proposes sealed bids (its policy + its budget
   + its needs). Resolve as blind first-price auction with the league's
   tie rule (lower standings wins ties). Update rosters and budgets.
4. **(Phase 3) Trade round.** Bots propose offers to the counterparty whose
   needs best complement theirs; counterparty policy accepts if its own
   marginal points gain clears a threshold.
5. Advance week; repeat to season end; score final roto standings exactly as
   the existing forecast does (tie splits, qualifying minimums per draw).

Run ~500-1,000 full-season rollouts per configuration. Runtime target: the
weekly tick must stay vectorized where possible; budget ~10-30s per
configuration, which is fine for overnight strategy sweeps.

### 3.3 Bot policy classes (phase-in order)

- **Greedy-Points** (baseline): each week bid on the FA with the highest
  marginal standings points for that team; bid amount = clearing-price p50
  scaled by desperation (points behind leader) and remaining budget.
- **Budget-Pacer**: greedy, but shades bids to hold reserves proportional to
  remaining weeks (models the disciplined managers).
- **Variance-Seeker** (trailer behavior): teams >N points back overweight
  high-spread targets (closers-in-waiting, call-ups) and punt their dead
  categories when choosing targets. This is the behavior that erodes a
  leader's cushion; getting it roughly right matters more than any other
  modeling choice.
- **Passive**: bids only on injury replacements. Some real managers are this.
- **Per-team assignment**: fit each real opponent to a policy + aggression
  parameter using their observed 2025-2026 transaction histories (bids per
  week, average bid size, call-up appetite). Crude fitting is fine; the
  robustness analysis (below) covers the error.

### 3.4 Trade Winds policy variants (what we actually compare)

- Hold: never bid unless injury-forced (pure status quo baseline)
- Defend: outbid the top threat from the weekly threat list
- Accumulate: standard greedy-points
- Variance-min: prefer low-spread, high-floor targets; spend to reduce
  category cushions below the at-risk threshold
- Spend-down schedules: linear vs back-loaded vs front-loaded FAAB pacing

## 4. Phases and effort

| Phase | Scope | Effort | Output |
|---|---|---|---|
| 0 | Factor-exposure noise: one league-offense factor per side, team loadings from roster composition, factor variance shrunk by season fraction observed. Pure addition to the existing MC, no agents. | ~1 day | More honest static P(1st); differential exposure report ("your roster's beta to a juiced ball") |
| 1 | Wire-only ABM: weekly tick, greedy bots, no trades, Trade Winds greedy too | ~2-3 days | Adversarial P(1st); FAAB option-value curve; threat list |
| 2 | Policy ensembles + robustness: per-team fitted policies, opponent-world sampling, our policy menu, regret table | ~2-3 days | Robust strategy recommendation; sensitivity tornado |
| 3 | Trades: offer generation from complementary needs (shop-targets machinery), acceptance thresholds, leaguewide trade market | ~3-5 days | Deadline planning; which rival pairings hurt us most |
| 4 (optional) | Best-response iteration: re-optimize our policy against the fitted world, once or twice (NOT full self-play; diminishing returns) | ~2 days | Sharper "optimal within class" policy |

## 5. Reading the outputs correctly

- **P(1st) under active opponents** is the headline. Expect it below the
  static number; the gap between the two IS the measured value of opponent
  adaptation, which is itself an interesting quantity.
- **Optimal strategy** claims are conditional: best within the tested policy
  menu, against the modeled opponents. The sim cannot certify a true
  equilibrium and should never be quoted as if it could.
- **Robust strategy** is the more defensible product: a strategy whose
  worst-case regret across opponent worlds is small. Prefer reporting
  "Defend beats Hold in 78% of opponent worlds and never loses more than
  2 points of P(1st)" over "Defend is optimal."
- **Threat lists and option-value curves** are the most actionable weekly
  outputs and the least sensitive to modeling error, because they compare
  actions within the same simulated world rather than across worlds.

## 6. Validation before trusting it

1. **Backtest the bots against history**: run the wire simulation from
   April 2026 with real rosters and check that simulated league-wide FAAB
   spend, bid sizes, and add counts track the real 2026 transaction log.
   Same against 2025. Bots need to be boring-realistic, not clever.
2. **Ablation**: adversarial P(1st) with all-Passive bots must reproduce the
   static forecast within noise. If it does not, the tick machinery has a bug.
3. **Calibration report** like the forecast snapshots: log every sim-vs-real
   week during the remaining season and inspect in October.

## 7. Known risks and honest limits

- **Garbage opponent models poison everything downstream.** Mitigation:
  robustness over ensembles (phase 2) is not optional polish; it is the
  main event.
- **Wire composition is the weakest data**: who becomes available mid-season
  is hard to model. Calibrate the call-up stream to history and accept
  roughness; report sensitivity.
- **Compute**: full-season rollouts with per-week bidding are ~26x the work
  of a static draw. Vectorize stat accrual; keep policies cheap; cache
  marginal-points evaluations per (roster-hash, player).
- **Do not over-trust small probability differences.** With 500 rollouts,
  differences under ~3 points of P(1st) between strategies are noise;
  report Monte Carlo error bars on every comparison.
- **The model still cannot see** front-office reality: real trades happen for
  human reasons (keeper dynasties, tilt, friendship). Trade phase outputs are
  market maps, not predictions.

## 8. The Ken Brief (communication layer)

The ABM's user-facing product is a short weekly brief for Ken, written in
plain league English. The math lives in the dashboard; the brief carries only
decisions. This layer is part of the build, not an afterthought: the sim's
outputs (threat list, option-value curve, robust-strategy comparison) map to
fixed sentence templates so the brief generates itself.

### 8.1 Hard rules for the generated text

1. Every recommendation is one line: ACTION VERB + player + number + deadline.
   "Bid 12 on Abner Uribe Monday." Never "consider" or "monitor."
2. One reason per recommendation, in league terms, never model terms.
   Say "three teams are within eight saves of us." Never "SV leverage is
   GAINABLE with gap_up 0.7" or "EV +4.2 units."
3. Confidence is a plain phrase from a fixed ladder:
   "near lock" (>85% of sims) / "solid bet" (65-85) / "coin flip" (45-65) /
   "long shot, cheap insurance" (<45 but low cost).
4. Probabilities become natural frequencies when they must appear at all:
   "in 8 of 10 ways the rest of the season plays out" not "80%".
5. Robustness in one sentence pattern: "This helps whether the league gets
   aggressive or sits on its hands." A strategy that is NOT robust gets:
   "Only worth it if [named condition]; skip otherwise."
6. The don'ts matter as much as the dos: every brief names at least one thing
   NOT to do and why, in the same plain register ("Skip the hitter market;
   our bats are maxed and a pickup would not move a single category").
7. Length cap: five recommendations, one screen, no tables of numbers.
8. Banned vocabulary in the brief: SGP, EV, units of value (FAAB units are
   fine, they are league currency), quantile, p50, marginal, variance,
   regret, Monte Carlo, model, simulation ("our numbers" is the approved
   phrase), leverage class names, z-scores.

### 8.2 Template skeleton

```
Subject: Trade Winds week of [date]

Where we stand: [one sentence: rank, cushion in plain terms, trend].

Do this Monday:
1. [action + number + deadline]. [one plain reason]. [confidence phrase]
2. ...

Do NOT: [one named temptation to skip + reason].

Watching: [top threat]. If [rival] gets [player], it costs us [plain
consequence]. Worth outbidding up to [number].

Budget check: we have [N] left; plan says hold [M] for [month/reason].
```

### 8.3 Mapping sim outputs to sentences

| Sim output | Brief sentence pattern |
|---|---|
| Robust-strategy winner | "Do this Monday" items 1-2 |
| Threat list top entry | the "Watching" paragraph |
| FAAB option-value curve | the "Budget check" line |
| Negative-EV categories (maxed) | the "Do NOT" line |
| Adversarial P(1st) drift week over week | the "Where we stand" trend clause |

## 9. Decision points for later

- Whether phase 0 (factor exposure) changes P(1st) enough to matter before
  investing in agents.
- Whether to fit opponent aggression from history (phase 2) or hand-set from
  league knowledge (Kenneth knows these managers; a 15-minute interview may
  beat any fitting).
- Where to surface results: a new dashboard tab vs a weekly emailed report
  alongside the Monday automation.
