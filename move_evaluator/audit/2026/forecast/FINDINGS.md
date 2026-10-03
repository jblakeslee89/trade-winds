# 2026 Standings Forecast Audit

All tables come from `run_audit.py` (about 2 minutes), written to `tables/` and `accuracy_over_time.png`.

## Summary

1. Over 18 usable snapshots (Jun 3 to Sep 21) the forecast's mean absolute error was 7.1 roto points per team. Assuming today's standings hold had an error of 6.2. The forecast won on only 2 of 21 dates.
2. The forecast's predicted move from current to final standings correlated 0.02 with the actual move (slightly negative after July). Its accuracy came from the banked standings inside it.
3. On category totals the forecast beats prorated pace (12.6% vs 15.3% of league spread at Jul 4), but that does not carry through to roto points. Pace and shrunk-pace give the same ranks as current standings.
4. Bias: from July on, projected rest of season ran 2 to 7% high for hitting (SB 7%) and 17 to 27% low for saves (closers change hands). League totals ran 1 to 3% high even on Sep 21, consistent with a date mismatch between banked totals and the projection file.
5. The Monte Carlo is badly overconfident: re-run as of Jul 1 and Jul 4, its 80% intervals held 3 to 5 of 12 final scores; real errors were about 2.2x the simulated spread.
6. Jul 4 gave Trade Winds a 62% title chance; Jul 1 gave 30%.
7. The ABM matched the static model on point error (9.1 to 9.3 vs 9.0) and gave the champion lower title odds (45% or 32% vs 62%).
8. Defects: an empty roster scrape on Aug 3 broke the Bombers' line and distorted all teams (one team off by 50 points); `forecast_quality.py` and `league_drift.py` were never committed (silent failure in a clean checkout); `apply_pa_adjustment` inflates projected AVG about .021; nothing checks that input dates line up.
9. The preseason forecast had no skill: error 14.8 vs 12.5 for "every team 65", rank correlation 0.26 (Lancers projected 1st, finished 11th; Legacy projected 10th, finished 3rd).
10. For 2027: lead with current standings plus an empirical error band, fix the defects, store the simulation and input ages in every snapshot, freeze the ABM.

## Key tables

| Window | n | Forecast error | Standings error | Forecast rank corr | Standings rank corr |
|---|---|---|---|---|---|
| June (old method) | 5 | 9.55 | 8.62 | 0.75 | 0.76 |
| Jul 4 to Jul 27 | 7 | 7.87 | 6.57 | 0.84 | 0.82 |
| Aug 10 to Sep 21 | 6 | 4.29 | 3.63 | 0.94 | 0.96 |
| All usable | 18 | 7.14 | 6.16 | 0.85 | 0.85 |

Best weight on the forecast's projected move ("final = current + w x (forecast - current)"): June 0.35, Jul 4 to Aug 3 -0.23, Aug 10 on -0.26, pooled 0.03.

Empirical error band fitted on 2026: RMSE = 17.9 x (remaining season fraction)^0.64 points, giving an 80% half-width of about +/-15 points at mid-season, +/-10.6 with 30% left, +/-5.2 with 10% left. The simulation's band at Jul 4 was about +/-6.3.

Rest of season realized / projected from Jul 4: HR 0.97, RBI 0.95, R 0.98, SB 0.93, W 1.03, K 1.00, SV 1.17.

Team bias (forecast minus final): Hanover Shoes -18.9 (late surge, missed by every method), Trade Winds -5.7, Yankees +8.5, Globetrotters +8.1, Lancers +7.6.

## Recommendations for 2027

1. High: show current standings first with the empirical 80% band; show the forecast as a secondary column and grade it weekly against "standings hold".
2. High: fail loudly on bad inputs (any team under about 20 matched players or an empty projected line).
3. High: check input dates (standings scrape vs Steamer file within 24 h, neither older than 48 h); compute season elapsed from the standings scrape date.
4. High: commit `league_drift.py` and `forecast_quality.py` with tests (done on this branch).
5. High: add `"ab"` to `count_cols` in `apply_pa_adjustment`.
6. High: move season start/end dates into `league_config` per year.
7. Medium: scale rest-of-season hitting counting stats by about 0.96 (SB 0.93) and saves by about 1.15; recheck mid-2027.
8. Medium: stop the silent fallback to the old full-season method in season.
9. Medium: save simulation outputs, input ages, roster counts and a dated roster copy in every snapshot.
10. Medium: freeze the ABM; take it off the weekly path.
11. Low: if simulation bands are kept, inflate about 2.2x or replace with the empirical band.
12. Low: ask the commissioner whether the 900 IP / 4,200 AB minimums are per team or league-wide.

Keep: rebasing on banked category totals (cut errors about a third), top 14 hitters / 9 pitchers selection, name matching and Ohtani handling.

## Data notes

Rosters were never committed; rebuilt from the transaction log (10 of 12 teams exact at Jul 4). Category totals exist in git only for Jul 1 and Jul 4. Snapshots hold no simulation output. Some trades record only one side (Kyle Tucker). One season, 12 teams.
