# 2026 Valuation and Draft Tool Audit

Scope: `sgp_engine.py`, `draft_values.py`, `calibrate_draft_model.py`, `draft_tracker.py`, `app_draft.py`, `dashboard/tabs/draft_tab.py`. Run `run_audit.py` to regenerate the 35 tables (`tables.md`, `tables/*.csv`). Draft-day values come from commit 05fa1c6, which reproduces the draft-day cheat sheet within $0 to $3.

## Summary

1. Draft-day values ranked drafted players moderately (Spearman 0.47) and the full universe poorly (0.30). Pitcher ranking had almost no skill (0.08).
2. Values were too spread out: realized value = intercept + 0.47 to 0.74 x preseason value. Hitters valued $31+ returned 52% of value; $11-20 hitters 85%; $1-5 players 117% to 137%.
3. No alternative method beat the tool beyond random variation: z-scores +0.015 Spearman (CI -0.007 to +0.037), standings-points simulation +0.013, NFBC market dollars -0.007, playing time alone -0.057. Keep SGP.
4. The volatility discount averages $0.2 to $0.5 and predicts nothing (r = 0.01). Scarcity multipliers slightly hurt (catchers 0.81x before, 0.71x after the premium) and break budget conservation.
5. The 67/33 split sits inside the 64% to 71% range implied by every method. Keep it. Replacement level 168/108 also holds.
6. Denominators: the cache is stale (WHIP 0.0182 vs 0.0150 recomputed from its own data), the estimator depends on only the best and worst team, and steals changed regime after 2023. Fixing all of it moves values only $0.3 to $0.8 on average.
7. `TEAM_AB_FULL` = 5,500 understates AYRL team AB (about 7,000), overweighting AVG by about 28% (value effect mean $0.25).
8. Market: AYRL paid 1.2 to 1.25x value for the top 30 hitters in 2025 and 1.36x on the 12 logged 2026 picks. Pitchers sold at value. Hitters ranked 61-100 went at about 0.83x.
9. Preseason draft value explained 2% of final standings; drafted players' realized output explained about 55%. Trade Winds' draft ranked 7th of 12 and the team finished 1st, about +23 points over its draft through in-season moves.
10. Before March 2027: fix the shared draft file with two schemas, the $100 budget in the dashboard tab, 2026 hardcoding, AB rescaling bug, and draft recording. Ohtani keying is fixed.

Sample warning: one season of realized values, 12 teams, 12 logged 2026 prices, partial 2025 log (224 of 299 picks, 7 team totals over $260), no 2025 projections. Effects under about $2 per player or 0.03 Spearman are unproven.

## Key tables

Accuracy (T2_3): universe (404) Spearman 0.30, MAE $6.80 vs $7.09 for a constant guess; drafted (275) 0.47, $7.22 vs $8.07.

Calibration, realized / tool value: hitters $31+ 0.52, $21-30 0.76, $11-20 0.85, $1-5 1.17; pitchers $11-20 0.68, $1-5 1.37; SP valued $20+ 0.60; closers 0.61. Hitters valued $0 averaged $6.9 realized.

Stars: Ohtani $54 (realized $23), Witt $52 ($28), Judge $50 ($3), Soto $45 ($16), J. Rodriguez $43 ($17), Tucker $41 ($14), Crochet $33 ($0).

Undrafted players produced 33% of realized pitcher value and 15% of hitter value.

Denominators (selected): tool file HR 9.89, SB 8.68, SV 6.17, WHIP .0182; recommended (SD x 12-team gap, 2023-26) HR 9.02, SB 10.98, SV 7.32, WHIP .0131.

Team level: draft preseason value vs final points r = 0.13; points from draft alone (keep 23 drafted players all season) r = 0.75. Trade Winds: 65.5 points from draft alone (7th), 88 final. Stompers: 93.0 from draft alone (1st), 72 final.

Trade Winds' five stars cost $201 against $149 of tool value and returned $101.5. Cheap picks carried the draft: Moreno, Caglianone, Burns (about $4 to $5 value, about $19 realized each), Canzone and Caballero ($1, about $12).

## Recommendations for 2027

1. Fix draft recording and plumbing: one file schema, 2027 league_config, no year hardcoding, atomic saves, a non-bidding recorder with an "X of 276" counter and $260/23-man guards, reconcile against Ken's sheet before the room breaks. High confidence; decisive for every future calibration.
2. Fix AB rescaling in `apply_pa_adjustment`. High.
3. Shrink value spread when bidding: bid value = mean + 0.75 x (value - mean), renormalized to $3,120. Medium; about $5 to $10 less per star.
4. Do not pay the star premium: cap top 30 hitters at about value; target hitters ranked 61-100. Medium; likely the largest edge at the table.
5. Keep 67/33 for valuation (High); lean slightly to hitters at the table since pitcher returns are nearly unpredictable (Low to Medium).
6. Remove the volatility discount (High it does nothing); replace scarcity multipliers with positional replacement levels or drop them (Medium).
7. Rebuild the denominator cache with an SD-based estimator scaled to 12 teams, 2023 onward; set team AB/IP constants from CBS. Medium; small impact.
8. Rebuild the price forecast once a full price log exists (monotone, sums to budget, normalized names). Until then: tool value x 1.25 for the top 30 hitters, x 1.0 otherwise. Medium.
9. Keep the SGP framework. High for 2027.
10. Invest in in-season tools more than draft-day precision. Medium.
11. Ask Ken whether the 900 IP rule is per team or league-wide (Stompers estimated at 966 IP). Low.

## Data problems

The CBS 2026 draft page is mislabeled (three empty teams, picks under wrong headers); rosters were rebuilt from transactions and final rosters (`parse_cbs_draft.py`, `draft_2026_rosters.csv`). Five of seven non-TW picks in `draft_2026.json` carry the wrong team. NFBC ADP files are gitignored. `_cache/` is a regenerable extract; consider gitignoring it.
