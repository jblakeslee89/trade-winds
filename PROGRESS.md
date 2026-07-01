# Trade Winds Dashboard — Build Progress Log

> **Living document.** Every session should read this first and update it last.
> Last updated: 2026-03-23

---

## 1. Project Vision

A unified macOS desktop app called **Trade Winds Dashboard** that combines all existing tools
into one place for the commissioner (Ken) and team owner (John). Built in CustomTkinter for a
modern Mac look and feel.

### Tabs (left sidebar navigation)

| Tab | Purpose | Backend source |
|-----|---------|----------------|
| Move Evaluator | Pickup / Drop / Trade analysis with SGP delta + unit EV | `move_evaluator/` |
| Moves & Money | Weekly CBS scrape → Excel spreadsheet generator | `ayrl_tool/` |
| Roster Audit | Team category strengths/weaknesses + Trade Winds roster | `move_evaluator/` |
| Draft Tool | Pre-draft player rankings list; live bid recorder for auction | New (`dashboard/tabs/draft_tab.py`) |
| Data Refresh | Fangraphs imports, roster refresh, model retraining | `move_evaluator/` |
| Standings Forecast | Projected roto standings based on drafted players | `move_evaluator/` |
| Ask Claude | Chat with Sonnet to explain model output (DEFERRED) | Anthropic API |

---

## 2. Design System (from Trade Winds logo)

**Logo description:** Ship's wheel with crossed baseball bats, flowing banner reading
"TRADE WINDS", baseball stitching chevrons. Bold sports-team aesthetic.

```python
# theme.py constants
NAVY      = "#1B2A5E"   # deep navy (wheel border/outline)
BLUE      = "#1E6FD9"   # royal blue (banner, spokes) — primary accent
GOLD      = "#F5A623"   # amber/gold (center medallion) — highlight/active
RED       = "#CC2936"   # red (baseball stitching) — warnings, negative values
WHITE     = "#FFFFFF"   # text on banner

# App surface colors
BG_MAIN   = "#0E1421"   # very dark navy — main content background
BG_PANEL  = "#1A2540"   # slightly lighter navy — card/panel background
BG_SIDE   = "#111D38"   # darkest navy — sidebar background
BG_HOVER  = "#1E3060"   # sidebar item hover state
FG_DIM    = "#8899BB"   # muted foreground for secondary text
```

**Logo asset:** Save to `dashboard/assets/logo.png` (user to copy file).
Target display size in sidebar: 140 × 120 px.

**Framework:** CustomTkinter (`pip install customtkinter Pillow`)
Pillow needed for logo image rendering in CTk.

---

## 3. Directory Structure (target)

```
Trade Winds/
├── dashboard/                  # NEW — unified desktop app
│   ├── main.py                 # Entry point: python3 dashboard/main.py
│   ├── app.py                  # Main CTkApp + sidebar + routing
│   ├── theme.py                # Color constants, font sizes, CTk config
│   ├── tabs/
│   │   ├── __init__.py
│   │   ├── moves_tab.py        # Move Evaluator (pickup/drop/trade)
│   │   ├── ayrl_tab.py         # Moves & Money spreadsheet generator
│   │   ├── audit_tab.py        # Roster Audit
│   │   ├── draft_tab.py        # Draft Tool
│   │   ├── data_tab.py         # Data Refresh
│   │   └── forecast_tab.py     # Standings Forecast
│   └── assets/
│       └── logo.png            # Trade Winds logo (user saves here)
├── move_evaluator/             # EXISTING — backend unchanged
├── ayrl_tool/                  # EXISTING — backend unchanged
├── Trade_Winds_Scrape/         # OLD R prototype (archived)
│   └── 2024.csv                # Historical 2024 transactions (useful for bid model)
├── PROGRESS.md                 # This file
└── ayrl_bylaws_2026.md
```

**Architecture principle:** `dashboard/` is a thin UI shell.
All business logic lives in `move_evaluator/` and `ayrl_tool/` unchanged.
Dashboard tabs import from those packages — nothing is copied or duplicated.

---

## 4. Build Phases

### Phase 1 — Dashboard Shell (COMPLETE ✓)
**Goal:** Working app skeleton with sidebar, logo, and tab routing. No logic yet.

Tasks:
- [x] Create `dashboard/` directory tree
- [x] `pip install customtkinter Pillow` (customtkinter 5.2.2, Pillow 11.1.0)
- [x] `theme.py` — color constants, font sizes, `configure_theme()` function
- [x] `app.py` — CTkApp main window (1100×740, dark mode, title "Trade Winds Dashboard")
- [x] Sidebar: logo at top, nav buttons (Move Evaluator / Moves & Money / Roster Audit / Draft Tool / Data Refresh)
- [x] Content area: placeholder frames for each tab, routing on nav click
- [x] Active nav item highlighted in GOLD; Ask Claude shown as disabled (deferred)
- [x] `main.py` — entry point (`python3 dashboard/main.py` from project root)
- [x] Test: app launches and closes cleanly — CONFIRMED

**Logo:** Copied from Desktop → `dashboard/assets/logo.jpg` (ship's wheel + bats + banner)

---

### Phase 2 — Move Evaluator Tab (COMPLETE ✓)
**Goal:** Port existing Pickup/Drop + Trade functionality into dashboard.

Tasks:
- [x] `moves_tab.py` — CTkTabview inner bar (Pickup/Drop | Trade)
- [x] Pickup/Drop form: Player In, Player Out, Bid, Year, ROS toggle, Evaluate button, verdict banner, output textbox
- [x] Trade form: You SEND / You RECEIVE entries, Year, Evaluate Trade button, verdict banner, output textbox
- [x] Wire to `move_evaluator/evaluator.py` (lazy import inside worker thread for fast startup)
- [x] Full output format preserved: SGP delta, unit value, Phase 2 annotations, standings context, warnings
- [x] Enter key bound on all entry fields
- [x] Smoke-tested: app navigates to tab and closes cleanly — CONFIRMED

**Backend:** `move_evaluator/evaluator.py` — no changes

---

### Phase 3 — Moves & Money Tab (AYRL Tool) (COMPLETE ✓)
**Goal:** Port CBS scraper + spreadsheet generator into dashboard.

Tasks:
- [x] `ayrl_tab.py` — 4 sub-tabs: Generate Report, Deposit Payments, Team Balances, Settings
- [x] Dark Treeview via `ttk.Style("AyrlDark.Treeview")` (CTk has no native Treeview)
- [x] `CTkScrollableFrame` for Team Balances (replaces Canvas+Frame+Scrollbar)
- [x] CBS login, preview, generate all wired via background threads
- [x] Auto-connect on startup if saved credentials exist
- [x] Config shared with `ayrl_tool/` at `~/.ayrl_tool_config.json`
- [x] Smoke-tested: app navigates to tab and closes cleanly — CONFIRMED

**Note:** `Trade_Winds_Scrape/2024.csv` is historical transaction data from an old R
prototype. It is NOT a live scrape source. The live source is `ayrl_tool/scraper.py`.

---

### Phase 4 — Roster Audit Tab (COMPLETE ✓)
**Goal:** Port existing audit tab from `move_evaluator/app_eval.py`.

Tasks:
- [x] `audit_tab.py` — category standings Treeview (WEAK=red/STRONG=green), Hitters + Pitchers Treeviews
- [x] Wire to `move_evaluator/roster.py`, `team_profile.py` (lazy imports in worker thread)
- [x] Season year entry + Load Audit button + status label
- [x] IL players highlighted in GOLD; active players sorted above IL players
- [x] Log strip at bottom for messages
- [x] Smoke-tested: navigates cleanly, clean exit — CONFIRMED

---

### Phase 5 — Draft Tool Tab (COMPLETE ✓)
**Goal:** Pre-draft player rankings list for Ken to use at the auction.

Tasks:
- [x] `draft_tab.py` — player rankings Treeview (all players, sorted by UV by default)
- [x] Position filter chips: ALL C 1B 2B 3B SS OF SP RP (active chip highlighted in blue)
- [x] Sort selector: Unit Value, HR, RBI, R, SB, AVG, ERA, WHIP, W, K, SV
- [x] Live search bar (filters as you type)
- [x] Batters: HR/RBI/R/SB/AVG columns; Pitchers: ERA/WHIP/W/K/SV columns (others show —)
- [x] Top UV players (≥20) highlighted in gold; pitchers in blue tint
- [x] Bid Recorder card: click player to select, enter team + bid, "Draft Player" button
- [x] Draft action: removes player from list, saves pick to `data/draft_log/draft_{year}.json`
- [x] Budget Tracker card: 13-team grid (spent / left / picks), Trade Winds highlighted in gold
- [x] Drafted players strip: compact table showing pick#, player, team, bid, UV, +/- diff
- [x] Undo Last Pick button
- [x] Export CSV button (bid log → CSV for bid model training)
- [x] Existing draft log loaded on startup (resumes mid-draft)
- [x] Smoke-tested: navigates cleanly, clean exit — CONFIRMED

**Data output:** `move_evaluator/data/draft_log/draft_2026.json` — feeds bid model next year.

---

### Phase 6 — Data Refresh Tab (COMPLETE ✓)
**Goal:** Port existing Data Refresh tab from `move_evaluator/app_eval.py`.

Tasks:
- [x] `data_tab.py` — scrollable body with 4 action cards + log strip
- [x] Top control row: season year + force-re-download checkbox + Refresh Stats Data button
- [x] Fangraphs full-season card: fg_uuid entry (visible, saves to config), Import button, per-file grid (8 files, 2 columns), status label
- [x] Fangraphs ROS card: Import ROS button, per-file grid (6 files), status label
- [x] CBS Transaction History card: Fetch + Retrain Bid Model button, bid model status line
- [x] CBS Roster card: Refresh Rosters + Build Profiles button, roster status line
- [x] All workers lazy-import backends; credential read from `~/.ayrl_tool_config.json` (shared with Moves & Money)
- [x] Smoke-tested: navigates cleanly, clean exit — CONFIRMED

---

### Phase 7 — Ask Claude (DEFERRED)
**Goal:** Chat panel where Ken can ask "why is Player X valued at Y units?"

Requirements:
- Anthropic API key (user to obtain at console.anthropic.com)
- Context injection: current player eval output → system prompt
- Model: claude-sonnet-4-5 (or latest Sonnet)
- Simple chat UI: input box + scrolling response area

**Blocked on:** User obtaining API key.

---

### Phase 8 — Methodology Paper (LAST)
**Goal:** Accessible written explanation of all models and statistical techniques for Ken and John.

Topics:
- Projection blending (ATC/Steamer/ZiPS weights and rationale)
- SGP engine (what standings gain points measure, how denominators are calculated)
- Injury risk model (features, GradientBoosting, label tiers)
- PA/IP confidence scoring
- Opponent bid prediction (bid model, heuristic fallback)
- Roster weakness profiling (CategoryStrength, team profiles)
- Draft tool methodology (how unit values are computed pre-draft)

Format: Markdown → PDF via pandoc, or Word-compatible .docx

---

## 5. Completed Work (pre-dashboard)

### move_evaluator/ — COMPLETE
- Phase 1: Projection blending, SGP engine, basic evaluator UI
- Phase 2: Injury risk model (GradientBoosting), PA/IP confidence scoring
- Phase 3: Opponent bid prediction (bid model built; needs transaction JSON data to train)
- Phase 4A: Roster audit tab, CBS roster scraper, team category profiling

### ayrl_tool/ — COMPLETE
- CBS Sports login + transaction scraper
- Fee calculator (AYRL move cost rules)
- Excel spreadsheet generator ("Moves & Money")

### Recent bug fixes (2026-03-08 session)
- `standings_context.py`: rank fallbacks → `len(rows) + 1` sentinel
- `data_fetcher.py`: Statcast comment fixed; NFBC table column validation added
- `app_eval.py`: `invalidate_rate_baseline_cache()` wired into both FG import handlers
- `app_eval.py`: Roster Audit tab built (Phase 4B complete)

---

## 6. Data Inventory

| File | Location | Status |
|------|----------|--------|
| Fangraphs projection CSVs (12 files: full + ROS) | `move_evaluator/data/projections/` | Current |
| Standings 2021-2025 | `move_evaluator/data/league_history/` | Current |
| SGP denominators | `move_evaluator/data/league_history/sgp_denominators.json` | Current |
| Roster cache | `move_evaluator/data/rosters/` | Empty (needs live scrape) |
| Team profiles | `move_evaluator/data/rosters/` | Empty (needs roster scrape first) |
| Transaction JSONs (bid model training) | `move_evaluator/data/league_history/` | Empty; bid model uses heuristic fallback (40% of unit value) |
| 2024 transaction CSV (R prototype) | `Trade_Winds_Scrape/2024.csv` | Historical reference only |
| Draft log 2026 | `move_evaluator/data/draft_log/draft_2026.json` | Active (picks recorded) |
| Draft log 9988 (practice) | `move_evaluator/data/draft_log/draft_9988.json` | Practice draft |
| Cheat sheet 2026 | `move_evaluator/data/draft_log/cheat_sheet_2026.xlsx` | Current |
| Closer depth charts | `move_evaluator/data/closer_monkey/` | Current |
| FAAB SGP log | `move_evaluator/data/league_history/faab_sgp_log.jsonl` | Collecting (for 2027 arbitrage model) |

**Remaining gap:** No transaction JSONs for bid model training. To fix: use `ayrl_tool` to scrape historical CBS transactions and save via `bid_history.save_transactions()`.

---

## 7. Key Technical Decisions

- **Framework:** CustomTkinter (modern Mac look, minimal rewrite of existing Tkinter code)
- **Architecture:** Dashboard = thin UI shell; all logic stays in existing packages
- **Logo placement:** Sidebar top, 140×120px, file at `dashboard/assets/logo.png`
- **No Electron, no web server** — pure Python desktop app
- **Packaging (future):** py2app or briefcase to create a `.app` bundle for Ken

---

## 8. Session Log

| Date | What was done |
|------|--------------|
| Pre-2026-03-08 | Phases 1-4A of move_evaluator; ayrl_tool complete |
| 2026-03-08 | Bug fixes (standings_context, data_fetcher); rate baseline cache wiring; Phase 4B (Roster Audit tab); dashboard plan established; PROGRESS.md created |
| 2026-03-08 | Phase 1 complete: CustomTkinter shell with sidebar, logo, theme system, placeholder tabs, clean launch confirmed |
| 2026-03-09 | git repo initialized; John Blakeslee git identity set; Phase 2 complete: Move Evaluator tab with Pickup/Drop + Trade sub-tabs wired to evaluator.py |
| 2026-03-09 | Phase 3 complete: Moves & Money tab (ayrl_tab.py) — 4 sub-tabs, dark Treeview, CBS scraper wired, smoke test passed |
| 2026-03-09 | Phase 4 complete: Roster Audit tab (audit_tab.py) — category standings + hitter/pitcher treeviews, lazy import wiring, smoke test passed |
| 2026-03-09 | Phase 5 complete: Draft Tool tab (draft_tab.py) — rankings + position filters + search + bid recorder + budget tracker + drafted panel + export CSV |
| 2026-03-10 | Phase 6 complete: Data Refresh tab (data_tab.py) — Fangraphs full/ROS import, CBS history fetch + bid model retrain, roster scrape + team profiles |
| 2026-03-10 | Draft Tool polish: clickable column headers (▲/▼ toggle), correct high→low default for positive stats, ERA/WHIP default low→high, removed sort combobox; UV explanation label added; "Undo Selected" replaces "Undo Last" (click any drafted row to remove that pick) |
| 2026-03-10 | Trade Evaluator enhancements: (1) "Trading with:" dropdown shows the other team's category standings impact alongside yours (league ripple effects); (2) "Also DROP / Also ADD (FAAB)" optional fields chain post-trade moves into a single combined SGP verdict |
| 2026-03-19 | FAAB SGP decomposition logger wired into evaluator for 2027 cross-market arbitrage model; data refresh |
| 2026-03-23 | Added Mkt$ column to cheat sheet export; documentation audit and update (METHODOLOGY.md, README.md, DRAFT_DAY_GUIDE.md, SETUP_FOR_KEN.md, PROGRESS.md) |
