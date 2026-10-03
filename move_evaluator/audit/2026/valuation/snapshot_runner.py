"""Run the draft-day (commit 05fa1c6, 2026-03-23) valuation code on draft-day data.

Executed by run_audit.py as a subprocess with cwd = an extracted git archive
of that commit, so it imports the draft-day modules, not today's. It records
intermediate dollar values the live code does not expose:
  base_dollar      dollars after replacement-level allocation (no scarcity)
  pre_vol_dollar   after scarcity, before the volatility discount
  dollar_value     final draft-day value (what the cheat sheet showed)
Also writes the blended projections and rate baselines used.

Usage: python snapshot_runner.py <out_dir>
"""
import json
import sys
from pathlib import Path

import pandas as pd

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path.cwd()))

import draft_values as dv  # noqa: E402
import sgp_engine  # noqa: E402
from projections import get_blended_batting, get_blended_pitching  # noqa: E402

_orig_assign = dv._assign_dollars
_orig_vol = dv._compute_volatility_adjustment


def _assign(df, pool, spots):
    res = _orig_assign(df, pool, spots)
    res["base_dollar"] = res["dollar_value"]
    return res


def _vol(df, denoms):
    df = df.copy()
    df["pre_vol_dollar"] = df["dollar_value"]
    return _orig_vol(df, denoms)


dv._assign_dollars = _assign
dv._compute_volatility_adjustment = _vol

vals = dv.compute_draft_values(2026)
vals.reset_index().to_csv(out / "preseason_values_2026.csv", index=False)

bat = get_blended_batting()
pit = get_blended_pitching()
bat.to_csv(out / "blended_batting_2026-03-22.csv", index=False)
pit.to_csv(out / "blended_pitching_2026-03-22.csv", index=False)
(out / "rate_baselines_preseason.json").write_text(
    json.dumps(sgp_engine._compute_rate_baselines(), indent=2))
(out / "denominators_preseason.json").write_text(
    json.dumps(sgp_engine.load_or_compute_denominators(), indent=2))
print(f"snapshot values: {len(vals)} rows")
