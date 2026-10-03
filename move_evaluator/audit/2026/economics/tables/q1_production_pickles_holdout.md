| model                                                 |   n |   MAE |   MAE_bids>=10 |   bias |   spearman |   AUC>5 |   AUC>10 |   AUC>20 |   recall>10 |   precision>10 |
|:------------------------------------------------------|----:|------:|---------------:|-------:|-----------:|--------:|---------:|---------:|------------:|---------------:|
| Production GBM pickle (budget unknown)                |  82 |  8.54 |          20.12 |   3.54 |       0.24 |    0.71 |     0.66 |     0.70 |        0.44 |           0.17 |
| Production GBM pickle (replayed budget, winner known) |  82 |  5.59 |          19.03 |   0.46 |       0.29 |    0.79 |     0.80 |     0.93 |        0.56 |           0.45 |
| Production clearing p50 pickle                        |  82 |  4.79 |          28.96 |  -4.02 |       0.20 |    0.71 |     0.72 |     0.77 |        0.00 |         nan    |
