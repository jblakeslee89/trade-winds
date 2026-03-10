# Trade Winds Move Evaluator

Decision-support tool for AYRL fantasy baseball moves. Evaluates pickups, drops,
and trades in terms of both roto standings points gained/lost and AYRL unit value,
calibrated specifically to your league's universe and cost structure.

## What it does

For any proposed move (add, drop, trade) it returns:
- Roto point delta across all 5x5 categories vs. your current roster
- Unit value estimate for the player (what they're actually worth in AYRL units)
- EV verdict (positive/negative relative to your bid or cost)
- Opponent impact (who else wanted this player, what do they lose)
- Injury risk score (XGBoost fragility model)
- Playing time confidence (projected PA, lineup slot, injury-adjusted)
- Bid prediction for known AYRL opponents (Phase 3)

## Architecture

```
move_evaluator/
  data/
    projections/    Fangraphs CSVs (ATC, Steamer, ZiPS, Depth Charts)
    statcast/       Baseball Savant data via pybaseball
    il_history/     MLB Stats API injury transaction history
    prospects/      Fangraphs The Board CSVs
    nfbc_adp/       NFBC ADP snapshots
    league_history/ Derived from CBS transaction scrape
  models/
    injury_risk.pkl XGBoost fragility scorer
    pa_model.pkl    XGBoost playing time adjuster
    bid_model.pkl   XGBoost opponent bid predictor (Phase 3)
  projections.py    Projection blending + PA adjustment
  sgp_engine.py     Standings gain points calibrated to AYRL
  roster.py         AYRL roster state tracker
  evaluator.py      Core move evaluation engine
  opponent_model.py Opponent bid prediction
  prospect.py       Minor leaguer FV-to-stat curve
  data_fetcher.py   On-demand data refresh (pybaseball, MLB Stats API, NFBC)
  app_eval.py       macOS Tkinter UI
```

## Build phases

- **Phase 1:** Projection ingestion, SGP engine, basic evaluator UI
- **Phase 2:** XGBoost injury risk + playing time adjustment models
- **Phase 3:** Opponent bid prediction from AYRL transaction history
- **Phase 4:** Full roster audit dashboard + trade evaluator

## Data sources and costs

| Source | Cost | What it provides |
|---|---|---|
| Fangraphs membership | $80/year | ATC, Steamer, ZiPS, Depth Charts, Prospects CSVs |
| Baseball Savant (pybaseball) | Free | Statcast metrics, batting order history |
| Lahman Database | Free | Historical stats for model training |
| MLB Stats API | Free | IL history, roster transactions |
| NFBC ADP | Free (scrape) | High-stakes consensus ADP |

## Running

```bash
cd move_evaluator
python3 app_eval.py
```

Requires Python 3.11+ and dependencies listed in `requirements.txt`.
