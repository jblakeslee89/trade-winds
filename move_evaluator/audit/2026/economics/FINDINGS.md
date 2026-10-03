# 2026 Economics Audit: FAAB Bids, Unit Value, Fees

Regenerate every table: `/opt/anaconda3/bin/python3 move_evaluator/audit/2026/economics/run_all.py` (about 80 s; `tables/*.md|csv`, headline numbers in `tables/key_numbers.json`).

## Summary

1. No bid model beats a constant on typical error. The training median (2 to 3 units) has MAE 4.1 to 4.8 on every test year; the clearing-price p50 is effectively the median.
2. The per-team GBM shows skill only when told who won and that team's remaining budget (holdout AUC 0.84 for bids over 10). Used honestly before the auction (max over all teams) it overpredicts by 4 to 17 units; ranking skill swings 0.46 to 0.73 by year.
3. No model sees big bids coming: all six holdout bids of 20+ (Garcia 70, Lombard 58, Clark 41) cleared above the p90.
4. The "Platt" component was a curve fit (no probabilities), removed July 1. The quantile p90 that replaced it covers 83% to 95% by year; the p50 drifts.
5. Realized value: 2026 paid adds returned 0.085 SGP above a free pickup per unit (90% CI 0.044 to 0.132), about 8.5 standings points per 100 units.
6. $1 bids returned 0.45 SGP per unit; $10+ bids 0.038. Units spent before about May 25 returned 0.17 per unit; after, about zero (August's 398 units bought nothing measurable).
7. The tool prices 1 unit at about 0.8 SGP of full-season value, roughly 10x what the market delivered, and ignores the calendar. In-season evaluations defaulted to full-season projections.
8. Trade Winds spent early (61 units by Apr 30) and got the league's best paid-add return (+18.9 excess SGP: Varland, Moreno, Tolle, Baker). Running dry in August cost little.
9. Move volume tracks standings gains: after June 3, fees correlate 0.69 with beating the June 3 projection (n=12; 0.59 excluding TW). TW's 59 swaps netted about +23 SGP for about $1,475 of drop fees (about $65 per point).
10. Open defects: budget replay ignores traded units (4 teams replay past 100); CBS tags every 2026 pitcher "P", so RP/closer features are dead; NFBC market cache has no age filter. July "corrupted features" issue is fixed.

Data limits: losing bids are not recorded (winners only); 220 paid adds in 2026, 82 after the model cutoff; 12 teams.

## Key tables

Holdout (2026 after Jul 2, n=82):

| Model | MAE | Bias | AUC bid > 10 |
|---|---|---|---|
| Training median | 4.82 | -3.1 | n/a |
| Clearing p50 | 4.80 | -4.0 | 0.68 |
| GBM, winner known (not available before auction) | 4.66 | -0.6 | 0.84 |
| GBM, max over teams (honest) | 7.99 | +3.8 | 0.73 |

Value by bid size (2026):

| Bid | n | Units | Excess SGP per add | Excess SGP per unit |
|---|---|---|---|---|
| $0 | 153 | 0 | 0.00 | n/a |
| $1 | 65 | 65 | 0.45 | 0.45 |
| $2-4 | 86 | 219 | 0.28 | 0.11 |
| $5-9 | 39 | 243 | 0.57 | 0.09 |
| $10-19 | 18 | 237 | 0.50 | 0.04 |
| $20+ | 10 | 423 | 1.62 | 0.04 |

By timing: 18+ weeks left 0.166 per unit (CI 0.093 to 0.253); under 18 weeks -0.006 (CI -0.038 to 0.026). Hitters returned 0.02 per unit (191 adds), starters 0.18, relievers 0.16, ex-ante closers 0.15 (21 adds), call-ups 0.08 at twice the cost per add.

Team pacing: share of units spent in Mar-Apr vs final points, Spearman -0.01; realized FAAB excess SGP vs final points, 0.26 (n=12).

Fees and points, pooled 2021-26 (z within year): Spearman 0.41 (fees), 0.43 (adds). Confounded across seasons; within-season checks above point the same way.

## Recommendations for 2027

High confidence
1. Replace the bid stack with the historical median plus a lookup table of past winning bids for comparable call-ups and closers. Same accuracy, far less code, no false precision. If a bidder list is kept, rank teams by units remaining.
2. Price moves as ROS SGP above the best free alternative divided by a time-varying value of a unit: about 0.15 SGP per unit through May, 0.05 June to July, about 0 from August. Make ROS the default after Opening Day. Max bid = ROS excess SGP / lambda(t).
3. Spend 60 to 70% of units by Memorial Day, mostly in $1 to $5 bids; hold about 15 units through July for closer changes. Moving 40 units from August to April-May is worth about +6 standings points at 2026 rates.

Medium confidence
4. Keep making frequent swaps, each with a specific reason (average free swap gains about 0.15 SGP, about $160 per point at $25 a drop).
5. Use NFBC AWB as a "will this go big" flag after adding a 2-week age filter (AUC > 20 of 0.86 on 42 adds; runs about 4 units low).
6. Record traded units; derive SP/RP and closer roles from MLB game logs.

Low confidence
7. Hitters and call-ups look overpriced, closers slightly underpriced (one season).
8. Scrape losing bids if CBS exposes them.
9. Move the curated comps list (Griffin, Skenes) out of the code path.

Keep: the July 1 removal of the Platt sigmoid and Griffin multiplier; season-grouped CV.

## Note

During the audit, a test run outside these scripts retrained `models/bid_model.pkl` and `clearing_price_model.pkl` on 1,296 rows (including all of 2026) and modified the tracked `*_meta.json` files. `BidModel.load()` and `ClearingPriceModel.load()` silently train when a pickle is missing.
