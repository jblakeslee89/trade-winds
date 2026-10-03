### Q1 accuracy by snapshot

| date | file | primary | regime | elapsed | corrupt | mae_fc | mae_carry | skill_vs_carry | rho_fc | rho_carry | fc_leader | champ_proj_rank | live_leader |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-06-03 | 2026-06-03 | True | actual+ros | 0.37 |  | 10.75 | 9.00 | -0.19 | 0.68 | 0.74 | Big Reds Roids | 6 | Legacy |
| 2026-06-07 | 2026-06-07 | True | actual+ros | 0.39 |  | 10.33 | 8.67 | -0.19 | 0.74 | 0.77 | Big Reds Roids | 5 | Stompers |
| 2026-06-14 | 2026-06-14 | True | actual+ros | 0.43 |  | 9.08 | 8.08 | -0.12 | 0.75 | 0.71 | Big Reds Roids | 5 | Stompers |
| 2026-06-21 | 2026-06-21 | True | actual+ros | 0.47 |  | 8.58 | 8.75 | 0.02 | 0.78 | 0.77 | Trade Winds | 1 | Stompers |
| 2026-06-28 | 2026-06-28 | True | actual+ros | 0.51 |  | 9.00 | 8.58 | -0.05 | 0.78 | 0.80 | Trade Winds | 1 | Trade Winds |
| 2026-07-04 | 2026-07-04 | True | steamer_ros | 0.54 |  | 9.17 | 7.50 | -0.22 | 0.78 | 0.80 | Trade Winds | 1 | Trade Winds |
| 2026-07-06 | 2026-07-06 | True | steamer_ros | 0.55 |  | 9.17 | 8.17 | -0.12 | 0.78 | 0.82 | Trade Winds | 1 | Stompers |
| 2026-07-13 | 2026-07-13 | False | steamer_ros | 0.59 |  | 7.75 | 6.42 | -0.21 | 0.86 | 0.80 | Big Reds Roids | 2 | Trade Winds |
| 2026-07-13 | 2026-07-13_2 | True | steamer_ros | 0.59 |  | 7.42 | 5.92 | -0.25 | 0.87 | 0.83 | Trade Winds | 1 | Trade Winds |
| 2026-07-15 | 2026-07-15 | True | steamer_ros | 0.60 |  | 6.83 | 5.92 | -0.15 | 0.86 | 0.83 | Big Reds Roids | 2 | Trade Winds |
| 2026-07-16 | 2026-07-16 | False | steamer_ros | 0.61 |  | 6.67 | 5.92 | -0.13 | 0.88 | 0.83 | Trade Winds | 1 | Trade Winds |
| 2026-07-16 | 2026-07-16_2 | True | steamer_ros | 0.61 |  | 6.67 | 5.92 | -0.13 | 0.88 | 0.83 | Trade Winds | 1 | Trade Winds |
| 2026-07-20 | 2026-07-20 | True | steamer_ros | 0.63 |  | 7.42 | 6.25 | -0.19 | 0.87 | 0.82 | Trade Winds | 1 | Trade Winds |
| 2026-07-27 | 2026-07-27 | True | steamer_ros | 0.66 |  | 8.42 | 6.33 | -0.33 | 0.82 | 0.82 | Big Reds Roids | 2 | Trade Winds |
| 2026-08-03 | 2026-08-03 | True | steamer_ros | 0.70 | Bombers | 12.08 | 5.33 | -1.27 | 0.71 | 0.93 | Big Reds Roids | 3 | Trade Winds |
| 2026-08-10 | 2026-08-10 | True | steamer_ros | 0.74 |  | 7.25 | 4.83 | -0.50 | 0.86 | 0.93 | Big Reds Roids | 2 | Trade Winds |
| 2026-08-17 | 2026-08-17 | True | steamer_ros | 0.78 |  | 6.50 | 5.50 | -0.18 | 0.93 | 0.95 | Trade Winds | 1 | Trade Winds |
| 2026-08-24 | 2026-08-24 | True | steamer_ros | 0.82 |  | 5.50 | 5.00 | -0.10 | 0.92 | 0.94 | Trade Winds | 1 | Trade Winds |
| 2026-09-07 | 2026-09-07 | True | steamer_ros | 0.89 |  | 2.08 | 2.58 | 0.19 | 0.97 | 0.97 | Trade Winds | 1 | Trade Winds |
| 2026-09-14 | 2026-09-14 | True | steamer_ros | 0.93 |  | 2.58 | 2.17 | -0.19 | 0.98 | 0.98 | Legacy | 1 | Trade Winds |
| 2026-09-21 | 2026-09-21 | True | steamer_ros | 0.97 |  | 1.83 | 1.67 | -0.10 | 0.98 | 0.99 | Trade Winds | 1 | Trade Winds |

### Q1 category error (MAE as % of final league spread; bias = mean signed error)

| cat | mae% (all usable) | mae% Jun | mae% Jul-Aug3 | mae% Aug10+ | bias% Jun | bias% Jul+ | league ratio Jun | league ratio Jul+ |
|---|---|---|---|---|---|---|---|---|
| hr | 10.658 | 14.767 | 11.315 | 6.358 | -2.567 | 4.580 | 0.990 | 1.017 |
| rbi | 17.858 | 23.169 | 18.973 | 11.945 | -8.051 | 8.589 | 0.984 | 1.017 |
| r | 10.897 | 16.974 | 9.910 | 7.148 | -9.592 | 4.181 | 0.977 | 1.010 |
| sb | 5.450 | 8.428 | 5.276 | 3.200 | 0.545 | 2.427 | 1.006 | 1.027 |
| avg | 13.995 | 23.179 | 12.369 | 8.509 | 15.878 | 1.604 |  |  |
| w | 11.340 | 18.218 | 11.733 | 5.083 | -8.480 | 1.194 | 0.954 | 1.006 |
| k | 11.404 | 22.473 | 9.575 | 4.619 | -11.870 | 2.273 | 0.958 | 1.008 |
| sv | 8.092 | 14.828 | 7.975 | 2.633 | -10.582 | -2.600 | 0.782 | 0.947 |
| era | 13.743 | 21.454 | 14.368 | 6.484 | -18.836 | 1.176 |  |  |
| whip | 16.361 | 23.932 | 17.383 | 8.691 | -6.673 | 5.005 |  |  |

### Q2 window summary (primary, non-corrupt snapshots)

| window | n | mae_fc | mae_carry | mae_pts_shrink | mae_blend50 | rho_fc | rho_carry | champ_first_fc | champ_first_live |
|---|---|---|---|---|---|---|---|---|---|
| June (actual+ros, pre-rebase) | 5 | 9.55 | 8.62 | 9.50 | 8.70 | 0.75 | 0.76 | 2 | 1 |
| Jul 4 to Aug 3 (rebase) | 7 | 7.87 | 6.57 | 8.37 | 7.06 | 0.84 | 0.82 | 5 | 6 |
| Aug 10 to Sep 21 (rebase) | 6 | 4.29 | 3.62 | 6.33 | 3.92 | 0.94 | 0.96 | 4 | 6 |
| All usable | 18 | 7.14 | 6.16 | 8.00 | 6.47 | 0.85 | 0.85 | 11 | 13 |

### Q4 empirical error band (RMSE = 17.9 x remaining^0.64)

| remaining | fitted RMSE (pts) | 80% half-width (1.28 x RMSE) |
|---|---|---|
| 0.50 | 11.45 | 14.65 |
| 0.40 | 9.92 | 12.70 |
| 0.30 | 8.25 | 10.56 |
| 0.20 | 6.36 | 8.14 |
| 0.10 | 4.08 | 5.22 |
| 0.05 | 2.61 | 3.35 |

### Q2 pace baselines (only Jul 1 / Jul 4 have category totals)

| commit | asof | note | method | elapsed | hr | rbi | r | sb | avg | w | k | sv | era | whip | mean_cat_mae% | pts_mae | pts_rho |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5221d20 | 2026-07-01 | no category totals (early schema) |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| d92fbd9 | 2026-07-01 |  | pace | 0.52 | 13.98 | 18.94 | 12.73 | 7.51 | 19.72 | 19.12 | 13.78 | 7.35 | 17.41 | 29.29 | 15.98 | 7.83 | 0.80 |
| d92fbd9 | 2026-07-01 |  | pace_shrink50 | 0.52 | 15.83 | 17.50 | 13.17 | 10.99 | 14.31 | 16.77 | 10.63 | 11.90 | 15.25 | 16.47 | 14.28 | 7.83 | 0.80 |
| d92fbd9 | 2026-07-01 |  | forecast 2026-07-04 | 0.52 | 12.19 | 20.58 | 8.73 | 4.82 | 13.05 | 14.05 | 11.03 | 8.38 | 14.59 | 18.72 | 12.62 | 9.17 | 0.78 |
| d92fbd9 | 2026-07-01 |  | carry-forward points | 0.52 |  |  |  |  |  |  |  |  |  |  |  | 7.83 | 0.80 |
| e1786a1 | 2026-07-04 |  | pace | 0.54 | 14.00 | 17.95 | 12.16 | 7.01 | 18.09 | 18.76 | 14.58 | 6.41 | 16.04 | 28.37 | 15.34 | 7.50 | 0.80 |
| e1786a1 | 2026-07-04 |  | pace_shrink50 | 0.54 | 16.94 | 16.70 | 12.64 | 10.97 | 14.27 | 16.46 | 10.92 | 11.89 | 15.27 | 16.08 | 14.21 | 7.50 | 0.80 |
| e1786a1 | 2026-07-04 |  | forecast 2026-07-04 | 0.54 | 12.19 | 20.58 | 8.73 | 4.82 | 13.05 | 14.05 | 11.03 | 8.38 | 14.59 | 18.72 | 12.62 | 9.17 | 0.78 |
| e1786a1 | 2026-07-04 |  | carry-forward points | 0.54 |  |  |  |  |  |  |  |  |  |  |  | 7.50 | 0.80 |

### Q3 per-team bias (proj minus final points)

| team | final | mean_fc_err | mean_abs_fc_err | mean_carry_err | mean_fc_err_jun | mean_fc_err_jul+ |
|---|---|---|---|---|---|---|
| Trade Winds | 88.00 | -5.67 | 6.78 | -3.22 | -12.60 | -3.00 |
| Big Reds Roids | 82.00 | -1.03 | 3.31 | -4.89 | -2.80 | -0.35 |
| Legacy | 79.50 | -2.89 | 4.17 | -0.08 | -3.70 | -2.58 |
| Gems | 77.00 | -4.42 | 4.42 | -2.44 | -9.40 | -2.50 |
| Stompers | 72.00 | 4.25 | 5.08 | 6.58 | 5.20 | 3.88 |
| Globetrotters | 66.50 | 8.08 | 8.14 | 4.31 | 8.90 | 7.77 |
| Hanover Shoes | 62.50 | -18.94 | 19.61 | -17.83 | -22.70 | -17.50 |
| Bombers | 62.00 | 0.69 | 4.03 | 1.69 | -1.20 | 1.42 |
| Boulders | 61.50 | -3.86 | 3.92 | -1.61 | -5.10 | -3.38 |
| OGs | 48.00 | 6.75 | 7.64 | 6.97 | 14.80 | 3.65 |
| Lancers | 41.00 | 7.61 | 10.11 | 5.86 | 12.20 | 5.85 |
| Yankees | 40.00 | 8.53 | 8.53 | 4.67 | 13.20 | 6.73 |