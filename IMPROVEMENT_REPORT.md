# Trade Winds Improvement Report

Date: July 1, 2026. Scope: full project review (projection system, season forecast, move evaluator, FAAB/bid models, injury and PA models, draft tool, dashboard app, Moves & Money tool). Four parallel deep reviews were run; this is the consolidated, prioritized synthesis.

---

## Part 0: Things producing wrong numbers today

These are live defects, not refinements. Each one is currently distorting output you act on.

### 0.1 The projection blend never renormalizes by coverage
`METHODOLOGY.md` says a player covered by only Steamer and ZiPS gets weights renormalized to 35/(35+20). The code never does it. `blend_batting` (projections.py:305-325) accumulates `vals.fillna(0) * w`, computes the per-player coverage weight as `_coverage_weight` (projections.py:402), and never divides it back out. Nothing in the repo consumes `_coverage_weight`.

Result: a Steamer-only player gets ~35% of his real counting stats and a blended AVG of `0.35 x .280 = .098`. The PA adjustment partially masks counting stats (capped at 2.0x, projections.py:639), and never repairs rate stats. Pitching ERA/WHIP survive by accident (the weight cancels in the IP-weighted ratio) but W/K/SV/IP are deflated. The bug is copy-pasted into both ROS blend functions (projections.py:838-854, 940-954). This deflates exactly the players ZiPS was added to catch (rookies, partial-coverage players) and propagates into replacement level, unit values, draft values, and the forecast.

Fix: divide blended columns by `weight_totals` (floored), once, in a single extracted blend function.

### 0.2 Players missing from Depth Charts lose their whole counting-stat line
In `apply_pa_adjustment` (projections.py:634-647), a player absent from DC yields `scale = NaN`, which NaNs out HR/RBI/R/SB/H/BB/SO; SGP then silently reads 0. PA itself is restored but the counting stats are destroyed. Same in `apply_ip_adjustment` and both ROS variants (projections.py:681, 1008, 1048). Fix: `scale = scale.fillna(1.0)` in all four places. Five minutes.

### 0.3 The bid model was likely retrained on corrupted features
`_units_remaining_at_date()` (bid_history.py:260-304) replays every historical add by a team to compute remaining FAAB, but it is fed all seasons at once (bid_history.py:369) and never resets the 100-unit budget at year boundaries. With transactions_2021-2024 now on disk, a 2025/2026 bid replays five seasons of spending and `budget_fraction` collapses to ~0 for most rows. The May 31 `bid_model.pkl` retrain presumably learned from this. Two related defects: `BID_MAX = 80` silently deletes the most informative right-tail bids from training (your own comps record Skenes at 90 and Griffin at 85), and the ADP feature loads the most recent NFBC file for every season, so 2021-2024 rows are scored against 2026 ADP.

Fix: filter the replay by year, raise the guard to >100 with outlier review instead of silent deletion, make ADP contemporaneous or drop it, retrain on the full ~1,200 rows with season-grouped CV (random k-fold is currently leaking players across folds, so the 7.26 MAE is optimistic).

### 0.4 The dashboard's Moves & Money tab produces incorrect fee sheets
`dashboard/tabs/ayrl_tab.py` is a hand-ported fork of `ayrl_tool/app.py` that has diverged:
- `_get_team_balances` (ayrl_tab.py:642-654) never carries `has_paid_25`, so `fee_calculator.build_team_summary` defaults it False and re-charges the $25 IL fee to teams that already paid it. The flag is also never persisted back (ayrl_tab.py:888-894). This is the exact rule Ken's May 17 audit corrected.
- `_do_generate` (ayrl_tab.py:886) omits `season_deposit_pool`, so control totals fall back to `num_teams * 175`, wrong for every week after the first deposit payment.
- Exclusions, BL/PL drop reclassification, and trade-unit counterparties exist in `ayrl_tool/app.py` and `generate_weekly.py` but never made it into the dashboard tab.

The headless `run_weekly_auto.py` path is correct; the GUI path the commissioner is pointed at is the wrong one.

### 0.5 The updater eats local changes
`dashboard/updater.py:103-121` runs `git stash` before pulling and pops it only on pull failure. On success the stash is orphaned: one click of "Update Now" vanishes every uncommitted change (your working tree currently has ~40 modified files). Fix: pop on success too, or refuse to update on a dirty tree.

### 0.6 The 2026 standings-context feature is silently dead
`save_live_standings` writes `standings_2026.json` in an overall-points format with no `categories` key (scrape_standings.py:189-194, confirmed on disk). `standings_context._get_category_rows` requires `categories`, so every category returns None and `evaluator.py:1050-1052` swallows the failure. Every 2026 evaluation is missing its "Standings Position Impact" section and nobody is told. Fix: write live scrapes to a separate file, or better, scrape per-category standings (which also unlocks 0.7).

### 0.7 The season forecast mis-attributes YTD stats
`build_team_stat_lines` (season_forecast.py:264-372) sums each current roster player's full-season (YTD + ROS) line. A June trade acquisition brings his April stats to his new team; stats banked by dropped players vanish. Correct decomposition: `team_final = actual team category totals to date + sum of active-roster ROS projections`. The blocker is that the standings scraper only captures overall points; extending it to per-category totals fixes both this and 0.6.

### 0.8 Draft tool: two writers, one file, two schemas, plus the Ohtani bug
- `draft_tracker.save_state()` and `dashboard/tabs/draft_tab.py:_save_draft_log` write incompatible JSON to the same `draft_{year}.json` path. Tracker-format files make the dashboard tab silently show $0 spent for every team; dashboard-format files crash `DraftPick.from_dict`.
- The dashboard tab uses `UNITS_PER_TEAM = 100` for a $260 auction (draft_tab.py:54); every budget number is wrong by 2.6x, with no max-bid validation.
- `DraftTracker` keys drafted state on normalized name only (draft_tracker.py:244-246, 288). Under AYRL's dual-entity rule, once either Ohtani half is drafted the other half throws "already drafted" and disappears from the board. Guaranteed live failure, once a year, on the most expensive player in the room. Same bug in draft_tab.py:723-726. Fix: key on (name, side).
- `DRAFT_DAY_GUIDE.md` documents features ($Val/$Fcst, inflation, live recalibration, undo) that exist only in `app_draft.py`, while pointing users at the dashboard tab that has none of them.

### 0.9 ROS-mode playing-time confidence is systematically pessimistic
`pa_confidence.py` tiers key on full-season volume (550+ PA everyday, 180+ IP full SP). When `evaluate_move(use_ros=True)` supplies July ROS lines, every everyday player reads "Bench/platoon risk" and every ace reads "Limited SP role." Fix: prorate thresholds by season fraction. Related: injury risk is double-counted, because ATC/Steamer/ZiPS PA already embed durability and `_injury_pa_discount` shaves up to another 35% on top (pa_confidence.py:88-107).

---

## Part 1: Accuracy (methodology)

### 1.1 Close the calibration loop, everywhere
A consistent pattern across the project: calibration machinery exists, then the constants stay hardcoded.
- `load_calibrated_weights()` (projections.py:48-82) is dead code; the 45/35/20 blend is an uncalibrated prior from a FantasyPros study. Wire it into the blend functions and run the archive/calibrate cycle.
- `calibrate_weights.py` sums raw MAEs across stats, so K errors (~20) swamp AVG errors (~0.02). Divide each stat's MAE by its SGP denominator so the loss is in standings-gain units, which is the objective that actually matters. Also: the min_pa/min_ip inner join drops every bust and injury (survivorship bias), and rate-stat errors should be PA/IP-weighted.
- The draft hitting/pitching split (67/33) matches the observed 2025 split (68/32) but only via a print report; feed it back with shrinkage.
- Draft price calibration regresses 2025 prices on 2026 values, on unvalidated data: 2025 had 13 teams (pool $3380, not $3120), five teams' recorded totals exceed $260, ~75 endgame picks are missing, and at least one entry error exists (Suarez at C). Reconstruct 2025 ex-ante values from archived preseason projections with 2025 denominators, impute the missing $1 tail, fit a monotone curve per side, validate leave-one-team-out, and add 2026 actuals as a second season.

### 1.2 Value in marginal standings points, not raw SGP
The best analytic in the codebase, `strategy.category_leverage` (MAXED/GAINABLE/PUNT with gap-up and cushion), is exactly the correct frame, and the core evaluator ignores it. Consequences:
- A closer's SV SGP is credited fully (plus a +2 closer premium) even when you are locked into 3rd in saves.
- `evaluate_trade` compares summed SGP, penalizing 2-for-1 consolidation because it ignores the replacement player who fills the opened slot.
- Pickup EV has no replacement-level baseline: `ev_units = value_in - value_out - bid` scores +3 for a player when a near-equivalent sits free on the wire. `strategy.scan_free_agents` already builds the machinery.

Restructure the verdict as: change in forecast standings points, computed via the `_active_lineup` + `_cat_totals` approach already in strategy.py, with replacement fill for opened slots and the counterfactual best free agent shown alongside.

### 1.3 Model the league's actual rules
- The 900 IP Midgets Rule and 4200 AB REHAB Rule are modeled nowhere. A team forecast at 870 IP with an elite ERA is projected to win a category it will forfeit. `build_team_stat_lines` already carries `_ip`/`_ab`; add the check to the forecast and a threshold-pace gauge to the UI.
- Roto tie convention: `rank(method="min")` (season_forecast.py:425-428) gives tied teams the lower total; CBS splits points; use `method="average"`.
- SGP AVG marginal uses PA where AB belongs (sgp_engine.py:408-415), overcrediting walk-heavy hitters ~10%. `team_ab_full=5500` and `team_ip_full=1440` are hardcoded despite five seasons of actual AYRL totals on disk.
- Positional replacement in the draft model: one pool-wide replacement level (169th hitter) plus fixed scarcity multipliers zeroes out mid-tier catchers the room pays $5-15 for, breaks budget conservation (multipliers applied after dollars sum to the pool), and scales total price instead of surplus. Compute replacement per position slot from AYRL's roster structure and delete the multipliers.

### 1.4 Add uncertainty; it is already computed and then discarded
Cross-system SD (`_xsys_sd_*`) and Steamer q10/q90 spread (`_steamer_spread`) are built in projections.py:336-378 and used only for draft consensus grades. Meanwhile the forecast ranks point estimates in a league where the WHIP gap between adjacent teams is 0.018. A ~1,000-draw Monte Carlo sampling team category totals from those spreads, applying the IP/AB threshold rules per draw, yields P(rank <= k) and calibrated point bands at trivial cost. Same for moves: error bars on SGP deltas from cross-system disagreement are free.

### 1.5 Bid/FAAB prediction: one clearing-price model instead of two disagreeing ones
`faab_forecast` and `assess_opponent_impact` answer the same question with different machinery and can disagree on screen. Structural issues:
- The "Platt-calibrated" sigmoid has a hard ceiling near 11 units (`L_log = 2.39`); everything above comes from a 23-comp median, so the high end is comps, not a model.
- The 1.45 multiplier for ADP 150-200 call-ups was tuned to one observation (Griffin). That is memorization.
- Training only on auction winners (winner's curse) then using per-team predictions as if all 12 teams' bids were observed overstates competition.
- GBM with ~30 features on this sample size, evaluated by player-leaking random CV, is almost certainly not beating a simple model.

Better shape: a two-stage hurdle model (P(team bids at all | need, budget, player) then bid-size quantiles p25/p50/p90, teams shrunk toward the league mean) trained on the pooled corrected 6-season history, presented as one clearing-price distribution.

### 1.6 Retire the synthetic-label injury GBM
`injury_model.py` trains GradientBoosting on labels generated by a hand-written formula (injury_model.py:225-242). The model IS the formula, plus noise, plus pickle/version risk, and its age feature is permanently inert because the evaluator always passes `age=None` (evaluator.py:487). Either use the closed-form score directly (transparent, testable) or train on real outcomes; il_2021-2026 caches make labels like "IL days in season t+1" constructible.

### 1.7 In-season ROS is a single-system bet
`_true_ros_batting/_pitching` deliberately bypass the ROS blend because zipsdc/fangraphsdc "ROS" feeds return full-season lines, so the mid-season forecast rides on Steamer ROS alone. Better: keep Steamer's remaining playing time but blend rates (per-PA/per-IP) across systems.

---

## Part 2: The app (usability and consolidation)

### 2.1 One engine per job; the UI as a thin shell
The stated architecture principle ("dashboard tabs import from packages, nothing duplicated") is violated in the two places with the highest stakes:
- Moves & Money: three fee front ends (`ayrl_tool/app.py`, `ayrl_tab.py`, `generate_weekly.py`/`run_weekly_auto.py`) and three different trade-unit implementations that do not compute identical results. Keep `run_weekly_auto.py`'s engine (it has the QA gate and STATUS contract), fold in `generate_weekly`'s flags, make the dashboard tab call it, delete the rest.
- Draft: unify the dashboard tab on `DraftTracker`, port `app_draft.py`'s features (inflation, live recalibration, forecast, undo), fix the shared-file schema conflict.

Smaller duplication worth one sweep: name normalization exists in 4+ variants, NFBC lookup in 3, the AYRL team list is hardcoded in 4 files, the blend functions are 150-line near-quadruplicates, KNOWN column-alias maps in 3. Extract `names.py`, `nfbc.py`, one `_blend()`, one `league_config` constant.

### 2.2 Kill silent failure
Dozens of `except Exception: pass` blocks mean the app degrades invisibly: a dead standings parser, an expired fg_uuid, an unparseable CBS date format, a failed ROS refresh all look identical to "no data." Concretely:
- Count and surface unparseable-date transactions in the scraper (scraper.py:634-676) instead of silently filtering them; a CBS format tweak currently yields a clean, empty weekly report.
- Unrecognized CBS action strings classify as "Other" with a $0 fee (fee_calculator.py:394-401), violating "every transaction has a cost" silently; QA-gate this.
- Route swallowed exceptions into `result.warnings` / forecast metadata so the UI can display what was skipped.

### 2.3 A staleness banner, app-wide
Your own documented failure mode is "inflated forecast means stale ROS." Add a shared freshness strip: "Projections 12d | Actuals 3d | Rosters 1d | Steamer ROS 9d," red past thresholds (18h actuals, 48h ROS), shown on Forecast and Move Evaluator tabs. Add `ros_age_hours` / `actuals_age_hours` / `rosters_as_of` to `run_season_forecast` metadata. The silent ROS-refresh skip when fg_uuid is missing (projections.py:744-745) should warn loudly.

### 2.4 One-click weekly workflow
Surface `run_weekly_auto` in the dashboard: preview (QA-gate results + row table) then "Email to Ken" as the confirm action; show the pending-deposit and traded-unit queues as editable lists instead of hidden JSON; macOS notification on SENT/NO_CBS/NO_DATA/QA_FAIL; app-managed launchd schedule replacing hand-written one-shot shell wrappers. NO_CBS notifications should say exactly "Open Chrome, log into CBS, click Retry."

### 2.5 Explainability in the move screen
- Verdict as a waterfall: raw SGP value → PT adjustment → injury discount → closer adj → market cost → EV. Exposes double-discounts immediately.
- Per-category SGP delta colored by your leverage class (green GAINABLE, gray MAXED/PUNT, red touching an at-risk cushion).
- Provenance chips: "GBM (1,180 rows)" vs "heuristic fallback," "3/3 systems" vs "Steamer-only" per player (this badge alone would have exposed the coverage bug).
- Bid ladder: "bid 8 → ~40% win, 12 → ~65%, 18 → ~85%" once the clearing-price distribution exists.
- What-if wiring: cache the last forecast's matched player lines; a hypothetical move re-aggregates one team in milliseconds and shows "3rd → 2nd" next to the SGP delta.

### 2.6 Draft-day UX (the four hours a year that matter most)
In rough order of time saved per lot: typeahead on the draft entry field; a "nomination live" card showing value, inflation-adjusted value, each opponent's max bid and positional need (`get_team_needs` exists and is never rendered); budget pacing vs plan; persisted target/avoid lists with personal max prices; a nomination aid (sort undrafted by market-model premium at positions you have filled); price sanity confirm (>2.5x forecast); endgame mode ($1-tier shortlist per open slot with IP/AB threshold pacing); a "X of ~276 picks recorded, inflation unreliable below 60%" banner.

### 2.7 Platform direction
Do not rewrite the UI now. The threading discipline is genuinely good. But half of `dashboard/tabs/` is fighting Tkinter (five re-implementations of dark Treeview styling, a 315-line hand-rolled autocomplete), and every tab is fundamentally a dataframe view. Consolidate the engines first (2.1); once the UI layer is thin, a Streamlit or FastAPI+HTMX port is a week and solves Ken's packaging problem outright (no py2app, no Terminal setup). Near-term for Ken: `requirements.txt` including the packages SETUP_FOR_KEN.md omits (pybaseball, pycookiecheat/browser_cookie3, pywebview), a venv setup script, webview/paste-cookie login ported to the dashboard, and secrets moved from the plaintext, mode-644 `~/.ayrl_tool_config.json` (which currently stores a CBS password the tool cannot even use) into the Keychain, which `generate_weekly.py:42-56` already demonstrates.

---

## Part 3: Code health

1. **Tests: zero exist across the entire project.** Highest-value first: (a) pytest-ify `verify_may17.py` as a golden-master fee test and add a captured CBS HTML fixture pinning `parse_transactions`; (b) unit tests for `_merge_split_transactions`, ILPU ordering, and trade pairing (every one has dollar consequences); (c) a 20-line blend test with a partially covered toy player (would have caught 0.1 and 0.2); (d) DraftTracker save/load round-trip including corrupted files, max-bid rejection, and the two-way-player case; (e) `_units_remaining_at_date` (would have caught 0.3); (f) SGP rate-stat math and forecast tie handling.
2. **Atomic writes and crash recovery for the draft.** `save_state()` writes in place; a mid-write crash truncates the only copy of the draft log and the next launch hangs at "Loading projections..." because `load_state()` sits outside the worker's try block (app_draft.py:122-123). Write tmp + `os.replace()`, keep a rolling .bak, archive before reset.
3. **Pickle versioning.** Both .pkl models store no schema/sklearn version/training date/data hash. Store metadata beside the estimator, refuse mismatches loudly, prefer joblib and bare-estimator persistence.
4. **Performance.** `compute_all_unit_values` recomputed per evaluation (cache on file mtimes); `_match_player` re-normalizes both full frames per roster player (precompute a `_key` column; likely most of the Forecast tab's latency); `get_live_forecast` refits the calibration per row per refresh (cache keyed on pick count).
5. **Name matching by playerid.** `_match_player` first-partial-match resolves the two Luis Garcias arbitrarily; ids exist in both actuals and projections. Join on `playerid` with name fallback, and surface unmatched roster players in the UI with a persisted alias map.
6. **Housekeeping.** Delete or attic: `app_eval.py`, `run_weekly_oneshot.sh` (spent one-off), `verify_may17.py` (after pytest conversion), `draft_9988.json` (test artifact that `_load_draft_history` will happily glob), `.forecast_fix_backups/`, duplicate `process_fetch_result` in fangraphs_importer.py (defined twice, second shadows first). Gitignore `ayrl_tool/logs/`. Remove `"H"` from the holds alias list (projections.py:126). Replace `print()` in library modules with `logging`.

---

## Prioritized roadmap

**This week (small fixes, big blast radius):**
1. Blend coverage renormalization + `scale.fillna(1.0)` in all four PA/IP adjusters (0.1, 0.2)
2. Bid-history season reset, BID_MAX, ADP contemporaneity; retrain (0.3)
3. `has_paid_25` + `season_deposit_pool` in ayrl_tab, or point the tab at the run_weekly_auto engine (0.4)
4. Updater stash fix (0.5)
5. Ohtani (name, side) keying in tracker and tab (0.8)
6. pa_confidence ROS proration (0.9)

**This month (structural):**
7. Per-category standings scrape → rebase forecast on actual YTD totals + active-roster ROS; revives standings context (0.6, 0.7)
8. Consolidate Moves & Money on one engine, one-click weekly workflow in the dashboard (2.1, 2.4)
9. Staleness banner + surfaced warnings replacing silent excepts (2.2, 2.3)
10. Test suite seeds: fee golden masters, blend test, tracker round-trip (Part 3.1)

**Before the 2027 draft:**
11. Positional replacement levels; rebuild price calibration on reconstructed 2025 ex-ante values + validated data + 2026 actuals; unify the two draft tools; draft-day UX and crash-safety items
12. Marginal-standings-points verdict in the evaluator; Monte Carlo forecast with threshold rules
13. Two-stage clearing-price bid model + bid-ladder UI; retire or retrain the injury model on real IL outcomes
14. Then, with engines consolidated, decide on the Streamlit port for packaging/Ken
