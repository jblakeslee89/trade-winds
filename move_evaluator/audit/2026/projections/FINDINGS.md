# 2026 Audit: Projections, Playing Time, PA Confidence, Injury

All tables regenerate with `run_all.py --fresh` (about 80 s) into `tables/`; `tables/ALL_TABLES.md` collects them. Draft-day beliefs come from running the full `2ea832b` snapshot (code and data) offline.

## Summary

1. Keep the 45/35/20 ATC/Steamer/ZiPS talent weights. Fitted weights gain under 0.3% in sample and lose out of sample (cross-validated SSE: fitted -0.36%, equal weights -0.68%, versus current).
2. Depth Charts playing time is the weak link. Top 300 hitters realized 87% of projected PA; top 250 pitchers 78% of projected IP. Steamer's own PA came in at 99.8% for hitters.
3. Using the ATC/Steamer average PA instead of Depth Charts cuts hitter counting-stat RMSE 7 to 9% and hitter value RMSE 8% (3.97 to 3.66 SGP). Draft order barely changes. A flat haircut (about 0.85 PA, 0.80 IP) gets most of the gain.
4. In-season ROS projections beat every naive baseline at every snapshot. Raw Steamer ROS beat the tool's ROS blend, because the ZiPS-DC and Depth Charts "ROS" files are stale full-season lines. Steamer-only save rates were 18 to 30% more accurate.
5. YTD stats barely help for AVG, HR, RBI, ERA, W until late season (best YTD weight 0 to 0.10). They do carry weight for steals (0.2 to 0.35 by May/June), strikeouts, and especially saves (about 0.65 by late April).
6. The PA/IP confidence tier predicts nothing (AUC 0.52 to 0.56). For hitters it runs backwards (Moderate realized 83%, Speculative 101%); no hitter was ever rated High.
7. The legacy injury GBM was trained on synthetic labels. The draft board's injury label scored AUC 0.51 because `draft_values` passes `il_stints=0` and no age. The real-outcome IL model holds up (2026 AUC 0.586) but under-predicts IL rates for fantasy regulars (43% predicted, 53% observed).
8. Saves are extremely volatile: of 22 projected closers (15+ SV), half got under 50% of their projection; mean projected 27.1, actual 17.5. 52% of MLB saves came from pitchers projected under 5.
9. Two bugs in `apply_pa_adjustment` (projections.py): hits are rescaled to Depth Charts PA but at-bats are not, so H/AB disagrees with AVG by 10+ points for 84% of top hitters; the scale clip leaves 71 fringe hitters with per-PA rates inflated up to 3x.
10. Category totals (top players): HR 82%, R 84%, RBI 82%, SB 80%, W 79%, K 77% of projection. Talent-only (per PA/IP) the ratios are 90 to 102%, so nearly all of the shortfall is playing time.

## Key tables

Preseason playing-time source accuracy, top 300 hitters:

| Source | RMSE PA | Bias PA | Realized % |
|---|---|---|---|
| ATC | 157 | +43 | 90% |
| Steamer | 155 | +1 | 100% |
| ZiPS | 206 | +106 | 78% |
| Depth Charts (tool) | 170 | +58 | 87% |

Top 250 pitchers: ATC RMSE 45.4 IP (82% realized), Steamer 50.1 (77%), ZiPS 45.9 (85%), Depth Charts 48.9 (78%).

End to end with tool rates, hitter value RMSE: Depth Charts PT 3.97, Steamer PT 3.64, ATC/Steamer mean 3.66. Pitcher value RMSE: Depth Charts 3.39, ATC 3.29.

ROS vs baselines, value RMSE (lower is better):

| Snapshot | Side | Tool ROS | Steamer ROS | Prorated preseason | YTD pace | Regressed blend |
|---|---|---|---|---|---|---|
| Apr 27 | Bat | 3.28 | 3.16 | 3.49 | 4.11 | 3.31 |
| Apr 27 | Pitch | 2.74 | 2.64 | 2.98 | 4.00 | 2.79 |
| Jul 3 | Bat | 1.91 | 1.87 | 2.37 | 2.12 | 2.06 |
| Jul 3 | Pitch | 1.61 | 1.55 | 1.95 | n/a | n/a |

Note the selection caveat: players are chosen by projected value, so absolute bias figures are an upper bound. Comparisons between systems are fair.

## Recommendations for 2027

High confidence
- Stop taking preseason volume straight from Depth Charts. Use the ATC/Steamer mean PA/IP, or apply a 0.85 PA / 0.80 IP haircut to stars. Expected gain: about 8% lower hitter value error.
- Keep the 45/35/20 talent weights.
- Wire real IL history and age into the draft board's injury input (currently zeros).
- Fix the two `apply_pa_adjustment` bugs (rescale AB with H; consistent clip).

Medium confidence
- In season, use Steamer ROS alone (or weight it heavily) until the other ROS files are verified as true ROS lines.
- Tilt ROS save rates toward recent usage (about 0.5 YTD weight); add modest YTD weight for steals and strikeouts.
- Trim ROS volume about 10% hitters, 20% pitchers.
- Retire the PA confidence tier; show projected volume and IL history instead.
- Value preseason closers at about 65 to 70% of projected saves.

Low confidence
- Recalibrate the IL model intercept for regulars.
- Watch hitter rate optimism (3 to 10% low, steals worst) before correcting it.

## Data caveats

Only Apr 27, Jul 1 and Jul 3 ROS snapshots exist in git. YTD at each date came from MLB Stats API date-range totals (cached in `_cache/mlbapi/`, within one PA of Fangraphs). Players missing from both sources (6 hitters, 11 pitchers) count as zero playing time.
