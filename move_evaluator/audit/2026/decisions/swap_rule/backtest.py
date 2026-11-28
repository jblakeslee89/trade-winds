"""Swap verdict backtest on 2026 league swaps.

Prints the 2026 figures on the swap verdict, for the pace cap move_value.py
holds, and sets them beside the constants in the code:

  - direction accuracy and rank correlation for projection only, pace only
    and projection/pace blends, with 90% bootstrap intervals
  - the base rate (share of swaps where the added player was better)
  - how often a positive and a negative reading were right at the +/-0.3 SGP
    thresholds the evaluator uses
  - the same split before and after June 1, and Trade Winds against the rest
  - the pace weight chosen on eleven teams and scored on the twelfth

Input is swap_features.csv in this folder: one row per add-and-drop pair with
the tool's rest-of-season estimate, current pace and realized rest-of-season
SGP for both players, plus facts knowable on the move date (IL or sent-down
status, last-14-day usage and saves).

Run:      /opt/anaconda3/bin/python3 audit/2026/decisions/swap_rule/backtest.py
Rebuild:  add --rebuild to regenerate swap_features.csv first from
          ../tables/all_adds_scored.csv, data/il_history/il_2026.csv and MLB
          game logs (cached under ../cache; downloads what is missing).

The first version of this script (October 2026) scored a different family of
rules and printed no usable correlations; the 0.26 then quoted in the code
did not come from it. This version gives 0.23 for a 50/50 blend.

This is one season, scored with the audit's October tables. The constants in
move_value.py come from six seasons (audit/2026/six_season/run_all.py), which
also rescored these 2026 swaps with the rebuilt denominators and three
corrected player matches: base rate 55%, against the 61% printed here. Use this
script to see where the first figures came from, and the six-season one to
set anything.
"""
import sys
import warnings
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

warnings.filterwarnings("ignore")

HERE = Path(__file__).resolve().parent
ME = HERE.parents[3]                      # move_evaluator
FEATURES = HERE / "swap_features.csv"

GAIN_AT, LOSS_AT = 0.3, -0.3              # evaluator._sgp_verdict thresholds
MIN_RESULT = 0.25                         # direction is scored when |realized| >= this
N_BOOT = 4000


# ---------------------------------------------------------------------------
# Feature file (unchanged from the October build)
# ---------------------------------------------------------------------------

def rebuild_features() -> pd.DataFrame:
    sys.path.insert(0, str(HERE.parent))
    import data_layer as dl

    sc = pd.read_csv(HERE.parent / "tables" / "all_adds_scored.csv", parse_dates=["date"])
    sw = sc[sc.player_out.notna() & sc.realized_delta.notna() & sc.est_ros_delta.notna()].copy()
    sw["d"] = sw["date"].dt.date

    ids = dl.build_id_map()
    il = pd.read_csv(ME / "data" / "il_history" / "il_2026.csv", parse_dates=["date"])
    il["d"] = il["date"].dt.date
    desc = il["description"].str.lower().fillna("")
    il["ev"] = np.select(
        [desc.str.contains("placed") & desc.str.contains("injured"),
         desc.str.contains("activated") | desc.str.contains("reinstated"),
         il["type"].isin(["Optioned", "Designated for Assignment", "Released", "Outrighted"]),
         il["type"].isin(["Recalled", "Selected"])],
        ["il", "back", "down", "back"], default="")
    il = il[il.ev != ""]
    by_pid = {int(k): g.sort_values("d")
              for k, g in il.dropna(subset=["player_id"]).groupby("player_id")}

    def status(pid, d):
        g = by_pid.get(pid)
        if g is None:
            return ""
        g = g[g.d < d]
        return "" if g.empty else (g.iloc[-1].ev if g.iloc[-1].ev in ("il", "down") else "")

    def recent(pid, side, d, days=14):
        grp = "hitting" if side == "batting" else "pitching"
        gl = dl.fetch_gamelog(pid, grp)
        if gl is None or gl.empty:
            return 0.0, 0.0, 0.0
        w = gl[(gl.date >= d - timedelta(days=days)) & (gl.date < d)]
        prior = gl[(gl.date >= d - timedelta(days=45)) & (gl.date < d - timedelta(days=days))]
        if side == "batting":
            return float(w.pa.sum()), 0.0, 0.0
        return float(w.outs.sum() / 3), float(w.sv.sum()), float(prior.sv.sum())

    rows = []
    for r in sw.itertuples():
        pid_out = ids.get(dl.ckey(r.player_out))
        pid_in = int(r.in_mlb_id) if pd.notna(r.in_mlb_id) else ids.get(dl.ckey(r.player_in))
        side_out = r.out_side if isinstance(r.out_side, str) else r.side
        st = status(pid_out, r.d) if pid_out else ""
        use_o, sv14_o, svp_o = recent(pid_out, side_out, r.d) if pid_out else (0, 0, 0)
        use_i, sv14_i, svp_i = recent(pid_in, r.side, r.d) if pid_in else (0, 0, 0)
        rows.append(dict(status_out=st, use14_out=use_o, sv14_out=sv14_o, svprior_out=svp_o,
                         use14_in=use_i, sv14_in=sv14_i, svprior_in=svp_i))
    f = pd.concat([sw.reset_index(drop=True), pd.DataFrame(rows)], axis=1)
    f["elapsed"] = f["d"].apply(dl.season_frac_elapsed)
    f.to_csv(FEATURES, index=False)
    print(f"rebuilt {FEATURES.name}: {len(f)} swaps")
    return f


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def direction_and_rho(est: np.ndarray, y: np.ndarray) -> tuple[float, float, int]:
    m = np.abs(y) >= MIN_RESULT
    acc = float((np.sign(est[m]) == np.sign(y[m])).mean()) if m.any() else float("nan")
    rho = spearmanr(est, y).statistic if np.ptp(est) > 0 else float("nan")
    return acc, float(rho), int(m.sum())


def interval(est: np.ndarray, y: np.ndarray, rng) -> tuple[tuple, tuple]:
    accs, rhos = [], []
    n = len(y)
    for _ in range(N_BOOT):
        i = rng.integers(0, n, n)
        a, r, _n = direction_and_rho(est[i], y[i])
        accs.append(a)
        rhos.append(r)
    return (tuple(np.nanpercentile(accs, [5, 95])),
            tuple(np.nanpercentile(rhos, [5, 95])) if not np.all(np.isnan(rhos)) else (np.nan, np.nan))


def blend(g: pd.DataFrame, w: float) -> np.ndarray:
    return ((1 - w) * g.est_ros_in + w * g.ytd_pace_in
            - ((1 - w) * g.est_ros_out + w * g.ytd_pace_out)).to_numpy()


def main() -> dict:
    f = rebuild_features() if "--rebuild" in sys.argv else pd.read_csv(FEATURES, parse_dates=["date"])
    f["date"] = pd.to_datetime(f["date"])
    g = f.dropna(subset=["est_ros_in", "est_ros_out", "ytd_pace_in", "ytd_pace_out",
                         "realized_delta"]).reset_index(drop=True)
    y = g.realized_delta.to_numpy()
    rng = np.random.default_rng(7)
    scored = np.abs(y) >= MIN_RESULT

    try:
        sys.path.insert(0, str(ME))
        import move_value as mv
        cap = float(mv.PACE_WEIGHT_MAX)
    except Exception as exc:                          # pragma: no cover
        mv, cap = None, 0.75
        print(f"(could not import move_value: {exc}; using a pace cap of {cap})")
    weights = sorted({0.25, 0.5, 0.75, cap})
    SHIPPED = f"Blend, pace weight {cap:.2f} (shipped)"
    rules = {"Projection only": blend(g, 0.0), "Current pace only": blend(g, 1.0)}
    for w in weights:
        rules[SHIPPED if w == cap else f"Blend, pace weight {w:.2f}"] = blend(g, w)
    rules["Always say the add is better"] = np.ones(len(g))
    print(f"swaps: {len(f)} in the file, {len(g)} with complete estimates, "
          f"{int(scored.sum())} scored on direction (|result| >= {MIN_RESULT} SGP)\n")
    print(f"{'rule':36s} direction  90% interval   rank corr  90% interval")
    out = {}
    for name, est in rules.items():
        acc, rho, _n = direction_and_rho(est, y)
        (alo, ahi), (rlo, rhi) = interval(est, y, rng)
        rho_s = f"{rho:+.2f}   [{rlo:+.2f}, {rhi:+.2f}]" if rho == rho else " n/a"
        print(f"{name:36s}   {acc:.0%}     [{alo:.0%}, {ahi:.0%}]      {rho_s}")
        out[name] = (acc, rho)

    shipped = rules[SHIPPED]
    base_rate = float((y[scored] > 0).mean())
    says_gain, says_neg = (shipped >= GAIN_AT) & scored, (shipped <= LOSS_AT) & scored
    gain_hit = float((y[says_gain] > 0).mean())
    neg_hit = float((y[says_neg] < 0).mean())
    print(f"\nBase rate: the added player was better in {base_rate:.0%} of scored swaps.")
    print(f"Shipped blend reads +{GAIN_AT} or more on {int(says_gain.sum())} swaps: "
          f"right {gain_hit:.0%} of the time.")
    print(f"Shipped blend reads {LOSS_AT} or less on {int(says_neg.sum())} swaps: "
          f"right {neg_hit:.0%} of the time (so wrong {1 - neg_hit:.0%}).")

    print("\nBy slice (direction, rank correlation):")
    slices = {
        "Before June 1": (g.date < "2026-06-01").to_numpy(),
        "June 1 on": (g.date >= "2026-06-01").to_numpy(),
        "Trade Winds": (g.team == "Trade Winds").to_numpy(),
        "Other 11 teams": (g.team != "Trade Winds").to_numpy(),
    }
    for lab, m in slices.items():
        parts = []
        for name in ("Projection only", "Current pace only", SHIPPED):
            acc, rho, n = direction_and_rho(rules[name][m], y[m])
            parts.append(f"{name.split(',')[0].split(' (')[0]}: {acc:.0%}, {rho:+.2f}")
        print(f"  {lab:15s} n={int((np.abs(y[m]) >= MIN_RESULT).sum()):3d}   " + "   ".join(parts))
    early = direction_and_rho(shipped[slices["Before June 1"]], y[slices["Before June 1"]])
    late = direction_and_rho(shipped[slices["June 1 on"]], y[slices["June 1 on"]])

    # Pace weight chosen on eleven teams, scored on the twelfth.
    grid = np.linspace(0, 1, 11)
    oof, chosen = np.zeros(len(g)), []
    for team in g.team.unique():
        tr = (g.team != team).to_numpy()
        w = max(grid, key=lambda w_: spearmanr(blend(g, w_)[tr], y[tr]).statistic)
        chosen.append(round(float(w), 1))
        oof[~tr] = blend(g, w)[~tr]
    acc, rho, _n = direction_and_rho(oof, y)
    print(f"\nPace weight chosen on 11 teams, scored on the 12th: weights {sorted(set(chosen))}, "
          f"direction {acc:.0%}, rank correlation {rho:+.2f}")

    side_out = g.out_side.fillna(g.side)
    low_use = np.where(side_out == "batting", g.use14_out < 10, g.use14_out < 2)
    flagged = (g.status_out.fillna("") != "").to_numpy()
    print(f"\nDropped players flagged on the day: IL or sent down {int(flagged.sum())} of {len(g)}, "
          f"low use in the last 14 days {int(low_use.sum())}.")
    print(f"Mean estimate vs result (SGP): added {g.est_ros_in.mean():.2f} vs {g.realized_in.mean():.2f}, "
          f"dropped {g.est_ros_out.mean():.2f} vs {g.realized_out.mean():.2f}.")

    figures = {
        "SWAP_BASE_RATE": round(base_rate, 2),
        "SWAP_GAIN_HIT_RATE": round(gain_hit, 2),
        "SWAP_NEGATIVE_HIT_RATE": round(neg_hit, 2),
    }
    print("\nThis season beside the constants in move_value.py (set from six seasons):")
    for k, v in figures.items():
        have = getattr(mv, k, None) if mv else None
        print(f"  {k}: 2026 with the October scoring {v}, move_value.py {have}")
    half = rules.get("Blend, pace weight 0.50", shipped)
    print(f"\n2026 figures first quoted in the code (pace weight 0.50): projection only "
          f"{out['Projection only'][0]:.0%} / {out['Projection only'][1]:.2f}; blend "
          f"{direction_and_rho(half, y)[0]:.0%} / {direction_and_rho(half, y)[1]:.2f}.")
    print(f"Shipped blend ({cap:.2f}) before June {early[1]:.2f}, after {late[1]:.2f}.")
    return figures


if __name__ == "__main__":
    main()
