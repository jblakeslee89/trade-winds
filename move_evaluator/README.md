# Trade Winds

Unified desktop application for AYRL fantasy baseball. Combines an in-season move evaluator, a pre-draft auction tool, and a CBS transaction scraper into a single CustomTkinter dashboard.

## What it does

**Move Evaluator** (in-season): For any proposed move (add, drop, trade) it returns:
- SGP delta across all 5x5 categories vs. your current roster
- Unit value estimate (what the player is worth in AYRL FAAB units)
- EV verdict (net gain/loss after accounting for the drop and your bid)
- Opponent impact (who else is likely bidding and how much)
- Injury risk score (GradientBoosting fragility model)
- Playing time confidence (projected PA, lineup slot, injury-adjusted)
- Standings impact (how the move shifts your roto standings position)

**Draft Tracker** (pre-draft): Auction cheat sheet and live bid recorder:
- Blended projections (ATC 45%, Steamer 35%, ZiPS 20%) converted to dollar values
- Positional scarcity adjustments, consensus grades (A/B/C/D), volatility discounts
- Live inflation tracking and forecast recalibration during the auction
- Budget tracker, standings forecast, cheat sheet export

**Moves & Money** (commissioner tool): CBS Sports scraper that fetches transactions and calculates AYRL fees, generating an Excel spreadsheet for league payments.

## Architecture

```
Trade Winds/
  dashboard/                  Unified desktop app (entry point)
    main.py                   python3 dashboard/main.py
    app.py                    Main window, sidebar, tab routing
    theme.py                  Color constants, font system
    tabs/
      moves_tab.py            Move Evaluator (pickup/drop/trade)
      ayrl_tab.py             Moves & Money (CBS scraper)
      audit_tab.py            Roster Audit (category strengths)
      data_tab.py             Data Refresh (Fangraphs, CBS, models)
      forecast_tab.py         Standings Forecast (draft projections)
  move_evaluator/             Backend: valuation engine
    evaluator.py              Core move evaluation
    sgp_engine.py             Standings Gain Points calibrated to AYRL
    projections.py            Projection blending + PA adjustment
    draft_values.py           SGP-to-dollar conversion, scarcity
    draft_tracker.py          Live draft tracking + inflation
    roster.py                 AYRL roster state tracker
    team_profile.py           Category strength analysis
    standings_context.py      Historical standings lookup
    injury_model.py           GradientBoosting fragility scorer
    pa_confidence.py          Playing time confidence scorer
    bid_model.py              GradientBoosting opponent bid predictor
    bid_history.py            Bid model training data
    closer_monkey.py          Closer depth chart fetcher
    data_fetcher.py           Fangraphs, Statcast, MLB Stats API
    league_config.py          AYRL bylaws (teams, rosters, scoring)
    season_forecast.py        End-of-season projection
    move_value.py             Swap value (projection + pace), FAAB unit price
    weekly_capture.py         Weekly archive of inputs + scoring of every league move
    data/
      projections/            Fangraphs CSVs (ATC, Steamer, ZiPS, Depth Charts)
      league_history/         5 years of standings + SGP denominators
                              move_eval_log.jsonl (your evaluations),
                              move_scores_<year>.jsonl (every league move)
      weekly/                 Dated weekly copies of projections, stats, rosters,
                              standings and the closer chart (weekly_capture.py)
      draft_log/              Draft picks (JSON) + cheat sheet (XLSX)
      il_history/             MLB Stats API injury transactions
      rosters/                CBS-scraped team rosters
      closer_monkey/          Closer depth charts
    models/
      injury_risk_model.pkl   GradientBoosting fragility model
      bid_model.pkl           GradientBoosting bid predictor
  ayrl_tool/                  CBS integration: scraper + fee calculator
    scraper.py                CBS login, transaction fetch
    fee_calculator.py         AYRL fee math
    spreadsheet.py            Excel generator
```

## Data sources

| Source | Cost | What it provides |
|---|---|---|
| Fangraphs membership | ~$80/year | ATC, Steamer, ZiPS, Depth Charts projection CSVs |
| MLB Stats API | Free | IL history, roster transactions |
| Closer Monkey | Free | Closer depth charts and role rankings |
| CBS Sports (AYRL league) | Free | Rosters, transactions, standings |

## Running

```bash
python3 dashboard/main.py
```

Requires Python 3.11+ and dependencies listed in `requirements.txt`.

For detailed methodology, see [METHODOLOGY.md](METHODOLOGY.md). For draft day instructions, see [docs/DRAFT_DAY_GUIDE.md](docs/DRAFT_DAY_GUIDE.md).
