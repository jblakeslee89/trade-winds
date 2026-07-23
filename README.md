# Trade Winds

Fantasy baseball toolkit for the AYRL league: a desktop dashboard, a trade and move evaluator, and a weekly recap emailer.

## Components

- `ayrl_tool/` - league data scraper and weekly recap generator
- `dashboard/` - customtkinter desktop dashboard (standings, rosters, trends)
- `move_evaluator/` - evaluates proposed adds, drops, and trades against roster needs

Credentials are prompted at runtime or read from the local environment; nothing is stored in the repo.
