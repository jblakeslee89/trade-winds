### Q4 re-run point accuracy (current code, as-of data)

| run | det MAE | det RMSE | det rho | MC-mean MAE | unmatched | matches snapshot |
|---|---|---|---|---|---|---|
| jul01 | 10.25 | 11.73 | 0.67 | 9.53 | 4 | no snapshot that day |
| jul04 | 9.00 | 10.94 | 0.78 | 9.15 | 0 | 10/12 teams identical (off: OGs, Lancers) |

### Q4 interval coverage and title Brier

| run | variant | sigma_f | cover 50% | cover 80% | cover 90% | p_first champ | brier title (12-way) | mean MC sd (pts) | MAE of MC mean | RMSE of MC mean | sd of z |
|---|---|---|---|---|---|---|---|---|---|---|---|
| jul01 | full | 0.02 | 0/12 | 3/12 | 5/12 | 0.30 | 0.61 | 4.95 | 9.53 | 10.59 | 2.25 |
| jul01 | no_injuries | 0.02 | 0/12 | 3/12 | 5/12 | 0.32 | 0.59 | 4.70 | 9.43 | 10.51 | 2.33 |
| jul01 | no_factor | 0.02 | 0/12 | 3/12 | 5/12 | 0.30 | 0.62 | 4.95 | 9.53 | 10.59 | 2.25 |
| jul01 | no_bench | 0.02 | 0/12 | 4/12 | 6/12 | 0.31 | 0.60 | 4.89 | 9.40 | 10.46 | 2.26 |
| jul04 | full | 0.02 | 0/12 | 4/12 | 6/12 | 0.62 | 0.18 | 4.89 | 9.15 | 10.45 | 2.25 |
| jul04 | no_injuries | 0.02 | 0/12 | 4/12 | 6/12 | 0.62 | 0.17 | 4.67 | 8.89 | 10.23 | 2.29 |
| jul04 | no_factor | 0.02 | 0/12 | 5/12 | 6/12 | 0.61 | 0.18 | 4.89 | 9.14 | 10.44 | 2.25 |
| jul04 | no_bench | 0.02 | 0/12 | 4/12 | 6/12 | 0.62 | 0.18 | 4.83 | 8.91 | 10.21 | 2.22 |

### Q4 per-team (July runs)

| run | team | final | det | mc_mean | p10 | p90 | p_first | inside80 |
|---|---|---|---|---|---|---|---|---|
| jul01 | Trade Winds | 88.00 | 77.00 | 78.55 | 72.00 | 85.00 | 0.30 | False |
| jul01 | Big Reds Roids | 82.00 | 77.00 | 75.48 | 69.00 | 82.00 | 0.15 | True |
| jul01 | Legacy | 79.50 | 70.50 | 72.20 | 66.00 | 79.00 | 0.05 | False |
| jul01 | Gems | 77.00 | 71.00 | 70.59 | 66.00 | 76.00 | 0.01 | False |
| jul01 | Stompers | 72.00 | 77.00 | 76.95 | 71.00 | 82.00 | 0.16 | True |
| jul01 | Globetrotters | 66.50 | 78.00 | 77.57 | 70.00 | 85.00 | 0.28 | False |
| jul01 | Hanover Shoes | 62.50 | 36.50 | 40.00 | 34.00 | 46.00 | 0.00 | False |
| jul01 | Bombers | 62.00 | 74.50 | 71.59 | 64.00 | 78.00 | 0.05 | False |
| jul01 | Boulders | 61.50 | 57.00 | 56.50 | 50.90 | 62.00 | 0.00 | True |
| jul01 | OGs | 48.00 | 57.50 | 57.25 | 51.00 | 64.00 | 0.00 | False |
| jul01 | Lancers | 41.00 | 56.00 | 54.95 | 48.00 | 62.00 | 0.00 | False |
| jul01 | Yankees | 40.00 | 48.00 | 48.36 | 43.00 | 54.00 | 0.00 | False |
| jul04 | Trade Winds | 88.00 | 83.00 | 82.49 | 76.00 | 89.00 | 0.62 | True |
| jul04 | Big Reds Roids | 82.00 | 75.00 | 73.79 | 67.00 | 81.00 | 0.09 | False |
| jul04 | Legacy | 79.50 | 70.00 | 70.29 | 64.00 | 77.00 | 0.02 | False |
| jul04 | Gems | 77.00 | 75.00 | 72.98 | 69.00 | 77.00 | 0.02 | True |
| jul04 | Stompers | 72.00 | 76.00 | 76.97 | 72.00 | 82.00 | 0.14 | True |
| jul04 | Globetrotters | 66.50 | 74.00 | 73.35 | 66.90 | 80.00 | 0.07 | False |
| jul04 | Hanover Shoes | 62.50 | 35.50 | 39.04 | 33.00 | 45.00 | 0.00 | False |
| jul04 | Bombers | 62.00 | 72.00 | 72.08 | 65.00 | 79.00 | 0.05 | False |
| jul04 | Boulders | 61.50 | 58.00 | 57.03 | 51.00 | 63.00 | 0.00 | True |
| jul04 | OGs | 48.00 | 58.00 | 57.34 | 51.00 | 64.00 | 0.00 | False |
| jul04 | Lancers | 41.00 | 53.00 | 53.43 | 46.00 | 61.00 | 0.00 | False |
| jul04 | Yankees | 40.00 | 50.50 | 51.20 | 46.00 | 56.00 | 0.00 | False |

### Q3 rest-of-season realization (from Jul 1 / Jul 4 banked totals)

| run | cat | proj ROS (league) | realized ROS (league) | realized / proj | team-level corr | team MAE |
|---|---|---|---|---|---|---|
| jul01 | hr | 1536.500 | 1511.000 | 0.983 | 0.700 | 11.842 |
| jul01 | rbi | 5494.900 | 5281.000 | 0.961 | 0.344 | 34.725 |
| jul01 | r | 5557.500 | 5514.000 | 0.992 | 0.365 | 24.008 |
| jul01 | sb | 869.000 | 805.000 | 0.926 | 0.865 | 9.550 |
| jul01 | w | 419.100 | 436.000 | 1.040 | 0.583 | 5.408 |
| jul01 | k | 6804.500 | 6908.000 | 1.015 | 0.651 | 44.825 |
| jul01 | sv | 228.500 | 289.000 | 1.265 | 0.632 | 9.575 |
| jul04 | hr | 1508.900 | 1458.000 | 0.966 | 0.691 | 11.925 |
| jul04 | rbi | 5375.600 | 5129.000 | 0.954 | 0.271 | 35.700 |
| jul04 | r | 5431.900 | 5338.000 | 0.983 | 0.442 | 21.108 |
| jul04 | sb | 834.400 | 774.000 | 0.928 | 0.871 | 8.600 |
| jul04 | w | 411.600 | 425.000 | 1.033 | 0.454 | 5.783 |
| jul04 | k | 6704.900 | 6715.000 | 1.002 | 0.615 | 46.975 |
| jul04 | sv | 237.800 | 279.000 | 1.173 | 0.704 | 8.300 |

### Q5 ABM vs static (as of Jul 4)

| model | MAE | rho | P(1st) champ | brier title |
|---|---|---|---|---|
| static forecast, deterministic table | 9.00 | 0.78 |  |  |
| static forecast, Monte Carlo mean | 9.15 | 0.77 | 0.62 | 0.18 |
| ABM inputs, static MC (ablation) | 8.94 | 0.77 | 0.60 | 0.19 |
| ABM, FAAB bots, no trades | 9.30 | 0.82 | 0.45 | 0.37 |
| ABM, FAAB bots + trade market | 9.12 | 0.79 | 0.32 | 0.57 |
| carry-forward standings (Jul 4) | 7.50 | 0.80 |  |  |

### Q7 preseason scores

| method | MAE | rho | champ proj rank | P(1st) champ | brier title |
|---|---|---|---|---|---|
| preseason forecast, as built, deterministic | 15.50 | 0.26 | 3.00 | 0.09 | 1.02 |
| preseason forecast, as built, MC mean | 12.77 | 0.25 | 6.00 | 0.09 | 1.02 |
| preseason forecast, AB fixed, deterministic | 14.75 | 0.27 | 3.00 | 0.09 | 1.01 |
| preseason forecast, AB fixed, MC mean | 12.93 | 0.26 | 6.00 | 0.09 | 1.01 |
| everyone 65 points | 12.50 |  |  |  |  |
| 2025 final standings (12 teams) | 19.12 | -0.13 | 4.00 |  |  |

### Q7 preseason per team (AB fixed)

| team | final | proj_det | mc_mean | p_first | p10 | p90 | err |
|---|---|---|---|---|---|---|---|
| Trade Winds | 88.00 | 77.00 | 70.62 | 0.09 | 59.00 | 83.00 | -11.00 |
| Big Reds Roids | 82.00 | 76.00 | 77.32 | 0.26 | 67.00 | 87.00 | -6.00 |
| Legacy | 79.50 | 44.50 | 52.16 | 0.00 | 42.00 | 63.00 | -35.00 |
| Gems | 77.00 | 61.50 | 63.80 | 0.01 | 54.00 | 74.00 | -15.50 |
| Stompers | 72.00 | 75.00 | 73.13 | 0.08 | 64.00 | 82.00 | 3.00 |
| Globetrotters | 66.50 | 78.00 | 72.95 | 0.14 | 62.00 | 84.00 | 11.50 |
| Hanover Shoes | 62.50 | 65.00 | 64.80 | 0.02 | 54.00 | 76.00 | 2.50 |
| Bombers | 62.00 | 71.50 | 72.39 | 0.12 | 61.90 | 83.00 | 9.50 |
| Boulders | 61.50 | 42.50 | 46.51 | 0.00 | 36.00 | 57.00 | -19.00 |
| OGs | 48.00 | 64.50 | 62.75 | 0.01 | 51.00 | 74.00 | 16.50 |
| Lancers | 41.00 | 86.50 | 77.45 | 0.27 | 66.00 | 89.00 | 45.50 |
| Yankees | 40.00 | 38.00 | 46.11 | 0.00 | 36.00 | 56.00 | -2.00 |

### Q7 preseason categories

| metric | hr | rbi | r | sb | avg | w | k | sv | era | whip |
|---|---|---|---|---|---|---|---|---|---|---|
| MAE % of spread (as built) | 24.250 | 26.047 | 23.569 | 17.505 | 118.699 | 20.139 | 27.375 | 19.024 | 25.320 | 30.670 |
| league total proj/final (as built) | 1.065 | 1.044 | 1.011 | 1.053 | 1.097 | 0.924 | 0.947 | 1.085 |  |  |
| MAE % of spread (AB fixed) | 24.250 | 26.047 | 23.569 | 17.505 | 27.236 | 20.139 | 27.375 | 19.024 | 25.320 | 30.670 |
| league total proj/final (AB fixed) | 1.065 | 1.044 | 1.011 | 1.053 | 1.018 | 0.924 | 0.947 | 1.085 |  |  |

### Q7 draft roster reconstruction check

| team | html_n | recon_n | overlap |
|---|---|---|---|
| Big Reds Roids | 0 | 22 | 0 |
| Bombers | 23 | 23 | 23 |
| Boulders | 23 | 23 | 23 |
| Gems | 23 | 20 | 19 |
| Globetrotters | 23 | 23 | 23 |
| Hanover Shoes | 23 | 23 | 23 |
| Lancers | 23 | 23 | 23 |
| Legacy | 22 | 23 | 22 |
| OGs | 23 | 23 | 23 |
| Stompers | 23 | 23 | 23 |
| Trade Winds | 23 | 25 | 23 |
| Yankees | 22 | 23 | 22 |

Preseason summary: {"as built": {"inside 80%": "6/12", "unmatched": [["Boulders", "Scott Kingery", "batting"], ["Boulders", "Pablo Lopez", "pitching"]]}, "AB fixed": {"inside 80%": "6/12", "unmatched": [["Boulders", "Scott Kingery", "batting"], ["Boulders", "Pablo Lopez", "pitching"]]}}
