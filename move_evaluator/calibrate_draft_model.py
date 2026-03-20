"""
calibrate_draft_model.py -- Compare 2025 actual draft prices against model assumptions.

Since we don't have 2025 projections, this script:
  1. Analyzes the 2025 draft data for structural patterns (hit/pitch split,
     positional premiums, team tendencies, price distribution)
  2. Compares those patterns against draft_values.py assumptions
  3. Cross-references 2026 model values for players who appear in both
     (imperfect but reveals systematic model-vs-market gaps)
  4. Prints a calibration report with actionable findings

Run:  python3 calibrate_draft_model.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).parent
DRAFT_2025_CSV = BASE_DIR / "data" / "draft_log" / "draft_2025.csv"

# Model assumptions from draft_values.py
MODEL_HITTING_PCT = 0.67
MODEL_PITCHING_PCT = 0.33
MODEL_BUDGET = 260
MODEL_N_TEAMS = 13
MODEL_SCARCITY = {
    "C": 1.15, "SS": 1.05, "2B": 1.02, "3B": 1.00,
    "1B": 0.98, "OF": 1.00, "DH": 0.95,
}


def load_2025_draft() -> pd.DataFrame:
    df = pd.read_csv(DRAFT_2025_CSV)
    # Classify side
    df["side"] = df["position"].apply(lambda p: "pitching" if p == "P" else "batting")
    # Map draft positions to scarcity keys
    pos_to_key = {
        "C": "C", "1B": "1B", "2B": "2B", "3B": "3B", "SS": "SS",
        "OF": "OF", "UT": "DH", "CI": "CI", "MI": "MI",
    }
    df["scarcity_key"] = df["position"].map(pos_to_key)
    return df


def analyze_budget_split(df: pd.DataFrame) -> None:
    """Compare actual hitting/pitching budget split vs model assumption."""
    print("=" * 70)
    print("1. HITTING / PITCHING BUDGET SPLIT")
    print("=" * 70)

    total_spent = df["price"].sum()
    hit_spent = df[df["side"] == "batting"]["price"].sum()
    pit_spent = df[df["side"] == "pitching"]["price"].sum()

    hit_pct = hit_spent / total_spent
    pit_pct = pit_spent / total_spent

    n_hitters = len(df[df["side"] == "batting"])
    n_pitchers = len(df[df["side"] == "pitching"])

    print(f"  Total drafted (partial):  {len(df)} players, ${total_spent}")
    print(f"  Hitters:  {n_hitters} players, ${hit_spent}  ({hit_pct:.1%})")
    print(f"  Pitchers: {n_pitchers} players, ${pit_spent}  ({pit_pct:.1%})")
    print()
    print(f"  Model assumption:   {MODEL_HITTING_PCT:.0%} / {MODEL_PITCHING_PCT:.0%}")
    print(f"  Actual 2025:        {hit_pct:.1%} / {pit_pct:.1%}")
    delta = hit_pct - MODEL_HITTING_PCT
    if abs(delta) > 0.02:
        direction = "more on hitting" if delta > 0 else "more on pitching"
        print(f"  >>> AYRL spends {abs(delta):.1%} {direction} than model assumes")
    else:
        print(f"  >>> Within 2% of model assumption. Good calibration.")

    # Per-team breakdown
    print()
    print("  Per-team hit/pitch split:")
    team_side = df.groupby(["team", "side"])["price"].sum().unstack(fill_value=0)
    if "batting" in team_side.columns and "pitching" in team_side.columns:
        team_side["total"] = team_side["batting"] + team_side["pitching"]
        team_side["hit_pct"] = team_side["batting"] / team_side["total"]
        team_side = team_side.sort_values("hit_pct", ascending=False)
        for _, row in team_side.iterrows():
            print(f"    {row.name:20s}  ${row['total']:4.0f}  "
                  f"({row['hit_pct']:.0%} hit / {1 - row['hit_pct']:.0%} pitch)")
    print()


def analyze_positional_pricing(df: pd.DataFrame) -> None:
    """Compare actual positional premiums vs model scarcity multipliers."""
    print("=" * 70)
    print("2. POSITIONAL SCARCITY ANALYSIS")
    print("=" * 70)

    hitters = df[df["side"] == "batting"].copy()

    # Average and median price by draft position
    pos_stats = hitters.groupby("position")["price"].agg(
        ["count", "sum", "mean", "median"]
    ).sort_values("mean", ascending=False)

    print("\n  Avg price by draft position:")
    print(f"  {'Position':<8} {'Count':>5} {'Total$':>7} {'Avg$':>6} {'Med$':>6}  {'Model Mult':>10}")
    print(f"  {'-'*8:<8} {'-'*5:>5} {'-'*7:>7} {'-'*6:>6} {'-'*6:>6}  {'-'*10:>10}")
    for pos, row in pos_stats.iterrows():
        mult = MODEL_SCARCITY.get(pos, "n/a")
        if isinstance(mult, float):
            mult_str = f"{mult:.2f}"
        else:
            mult_str = str(mult)
        print(f"  {pos:<8} {row['count']:5.0f} {row['sum']:7.0f} "
              f"{row['mean']:6.1f} {row['median']:6.1f}  {mult_str:>10}")

    # Compute implied scarcity from actual prices
    # Use OF as baseline (1.00 in model)
    of_avg = pos_stats.loc["OF", "mean"] if "OF" in pos_stats.index else 1.0
    print(f"\n  Implied scarcity multipliers (vs OF avg = ${of_avg:.1f}):")
    for pos in ["C", "1B", "2B", "3B", "SS", "CI", "MI", "UT", "OF"]:
        if pos in pos_stats.index:
            implied = pos_stats.loc[pos, "mean"] / of_avg
            model_mult = MODEL_SCARCITY.get(pos, None)
            model_str = f"{model_mult:.2f}" if model_mult else "  --"
            diff = ""
            if model_mult:
                gap = implied - model_mult
                if abs(gap) > 0.05:
                    diff = f"  >>> gap: {gap:+.2f}"
            print(f"    {pos:<4}  implied: {implied:.2f}  model: {model_str}{diff}")
    print()


def analyze_price_distribution(df: pd.DataFrame) -> None:
    """Show how draft dollars distribute across price tiers."""
    print("=" * 70)
    print("3. PRICE DISTRIBUTION")
    print("=" * 70)

    bins = [0, 1, 5, 10, 15, 20, 25, 30, 35, 40, 50]
    labels = ["$1", "$2-5", "$6-10", "$11-15", "$16-20",
              "$21-25", "$26-30", "$31-35", "$36-40", "$41+"]

    for side_name, side_val in [("Hitters", "batting"), ("Pitchers", "pitching")]:
        subset = df[df["side"] == side_val]
        subset = subset.copy()
        subset["tier"] = pd.cut(subset["price"], bins=bins, labels=labels, right=True)
        tier_stats = subset.groupby("tier", observed=False)["price"].agg(["count", "sum"])
        total = tier_stats["sum"].sum()

        print(f"\n  {side_name}:")
        print(f"  {'Tier':<10} {'Count':>5} {'Total$':>7} {'% of $':>7}")
        for tier, row in tier_stats.iterrows():
            pct = row["sum"] / total * 100 if total > 0 else 0
            bar = "#" * int(pct / 2)
            print(f"  {tier:<10} {row['count']:5.0f} {row['sum']:7.0f} {pct:6.1f}%  {bar}")
    print()


def analyze_team_tendencies(df: pd.DataFrame) -> None:
    """Show per-team spending patterns that could inform opponent modeling."""
    print("=" * 70)
    print("4. TEAM SPENDING TENDENCIES")
    print("=" * 70)

    team_stats = df.groupby("team").agg(
        players=("price", "count"),
        total_spend=("price", "sum"),
        avg_price=("price", "mean"),
        max_price=("price", "max"),
        n_bargains=("price", lambda x: (x <= 3).sum()),
        n_splurges=("price", lambda x: (x >= 30).sum()),
    ).sort_values("total_spend", ascending=False)

    print(f"\n  {'Team':<20} {'Plrs':>4} {'Total$':>6} {'Avg$':>5} "
          f"{'Max$':>4} {'$1-3':>4} {'$30+':>4}")
    print(f"  {'-'*20:<20} {'-'*4:>4} {'-'*6:>6} {'-'*5:>5} "
          f"{'-'*4:>4} {'-'*4:>4} {'-'*4:>4}")
    for team, row in team_stats.iterrows():
        print(f"  {team:<20} {row['players']:4.0f} {row['total_spend']:6.0f} "
              f"{row['avg_price']:5.1f} {row['max_price']:4.0f} "
              f"{row['n_bargains']:4.0f} {row['n_splurges']:4.0f}")

    # Identify teams that are partial (likely missing data)
    print()
    partial = team_stats[team_stats["players"] < 15]
    if not partial.empty:
        print("  NOTE: These teams have <15 players (partial data):")
        for team, row in partial.iterrows():
            print(f"    {team}: {row['players']:.0f} players, ${row['total_spend']:.0f}")
    print()


def analyze_closer_premium(df: pd.DataFrame) -> None:
    """Check if closers/RPs command a premium in AYRL drafts."""
    print("=" * 70)
    print("5. CLOSER / RP PREMIUM")
    print("=" * 70)

    pitchers = df[df["side"] == "pitching"].copy()

    # Try to identify closers by price clustering and known closer names
    known_closers = {
        "Emmanuel Clase", "Josh Hader", "Devin Williams", "Edwin Diaz",
        "Andres Munoz", "Jeff Hoffman", "Robert Suarez", "Jhoan Duran",
        "Raisel Iglesias", "Felix Bautista", "Carlos Estevez", "Romano",
        "Tanner Scott", "Jorge Lopez", "Lucas Erceg", "Griffin Jax",
        "Brandon Finnegan", "Tylor Megill", "Zack Wacha",
    }

    pitchers["likely_rp"] = pitchers["player_name"].isin(known_closers)
    rp = pitchers[pitchers["likely_rp"]]
    sp = pitchers[~pitchers["likely_rp"]]

    print(f"\n  Starters (estimated): {len(sp)} players, avg ${sp['price'].mean():.1f}, "
          f"median ${sp['price'].median():.0f}")
    print(f"  Relievers (estimated): {len(rp)} players, avg ${rp['price'].mean():.1f}, "
          f"median ${rp['price'].median():.0f}")

    if not rp.empty:
        print(f"\n  Identified relievers:")
        for _, row in rp.sort_values("price", ascending=False).iterrows():
            print(f"    ${row['price']:2.0f}  {row['player_name']:<25s}  ({row['team']})")
    print()


def cross_reference_2026(df_2025: pd.DataFrame) -> None:
    """Match 2025 draft picks to 2026 model values to find systematic gaps."""
    print("=" * 70)
    print("6. CROSS-REFERENCE: 2025 ACTUAL vs 2026 MODEL VALUES")
    print("=" * 70)
    print("  (Using 2026 projections as proxy; player values shift year-to-year)")
    print()

    try:
        from draft_values import compute_draft_values
        model_df = compute_draft_values(year=2026)
    except Exception as e:
        print(f"  Could not load 2026 model values: {e}")
        print("  Skipping cross-reference analysis.")
        return

    if model_df.empty:
        print("  No 2026 model data available. Import projections first.")
        return

    # Normalize names for matching
    model_df["_name_lower"] = model_df["player_name"].str.lower().str.strip()
    df_2025["_name_lower"] = df_2025["player_name"].str.lower().str.strip()

    # Build lookup: name -> model dollar_value (take max if duplicated, e.g. Ohtani)
    model_lookup = model_df.groupby(["_name_lower", "side"])["dollar_value"].max().to_dict()

    matched = []
    for _, row in df_2025.iterrows():
        key = (row["_name_lower"], row["side"])
        if key in model_lookup:
            matched.append({
                "player_name": row["player_name"],
                "position": row["position"],
                "team": row["team"],
                "actual_2025": row["price"],
                "model_2026": model_lookup[key],
                "side": row["side"],
            })

    if not matched:
        print("  No player matches found. Name formats may differ.")
        return

    match_df = pd.DataFrame(matched)
    match_df["delta"] = match_df["actual_2025"] - match_df["model_2026"]
    match_df["pct_diff"] = match_df["delta"] / match_df["model_2026"].replace(0, np.nan) * 100

    n_total = len(df_2025)
    n_matched = len(match_df)
    print(f"  Matched {n_matched} of {n_total} draft picks ({n_matched/n_total:.0%})")

    # Overall correlation
    corr = match_df[["actual_2025", "model_2026"]].corr().iloc[0, 1]
    mae = match_df["delta"].abs().mean()
    median_ae = match_df["delta"].abs().median()
    mean_bias = match_df["delta"].mean()

    print(f"\n  Correlation (actual vs model): {corr:.3f}")
    print(f"  Mean Absolute Error:           ${mae:.1f}")
    print(f"  Median Absolute Error:         ${median_ae:.1f}")
    print(f"  Mean Bias (actual - model):    ${mean_bias:+.1f}")
    if mean_bias > 2:
        print(f"  >>> AYRL drafters pay more than model suggests (inflation / aggression)")
    elif mean_bias < -2:
        print(f"  >>> AYRL drafters pay less than model suggests (model overvalues)")

    # By side
    for side_name, side_val in [("Hitters", "batting"), ("Pitchers", "pitching")]:
        sub = match_df[match_df["side"] == side_val]
        if sub.empty:
            continue
        side_corr = sub[["actual_2025", "model_2026"]].corr().iloc[0, 1]
        side_mae = sub["delta"].abs().mean()
        side_bias = sub["delta"].mean()
        print(f"\n  {side_name} ({len(sub)} matched):")
        print(f"    Corr: {side_corr:.3f}  MAE: ${side_mae:.1f}  Bias: ${side_bias:+.1f}")

    # Biggest overvalued by AYRL (actual >> model)
    print(f"\n  Top 10 AYRL overpays (actual >> model):")
    over = match_df.nlargest(10, "delta")
    for _, row in over.iterrows():
        print(f"    {row['player_name']:<25s} {row['position']:<4s}  "
              f"actual: ${row['actual_2025']:2.0f}  model: ${row['model_2026']:2.0f}  "
              f"delta: ${row['delta']:+.0f}")

    # Biggest undervalued by AYRL (actual << model)
    print(f"\n  Top 10 AYRL underpays (actual << model):")
    under = match_df.nsmallest(10, "delta")
    for _, row in under.iterrows():
        print(f"    {row['player_name']:<25s} {row['position']:<4s}  "
              f"actual: ${row['actual_2025']:2.0f}  model: ${row['model_2026']:2.0f}  "
              f"delta: ${row['delta']:+.0f}")

    # By position: average bias
    print(f"\n  Average bias by position (actual - model):")
    pos_bias = match_df.groupby("position")["delta"].agg(["mean", "count"])
    pos_bias = pos_bias[pos_bias["count"] >= 3].sort_values("mean", ascending=False)
    for pos, row in pos_bias.iterrows():
        bar = "+" * int(max(0, row["mean"])) + "-" * int(max(0, -row["mean"]))
        print(f"    {pos:<4s}  (n={row['count']:2.0f})  bias: ${row['mean']:+.1f}  {bar}")
    print()


def main() -> None:
    print("\n" + "=" * 70)
    print("  AYRL DRAFT MODEL CALIBRATION REPORT")
    print("  2025 Actual Draft Prices vs Model Assumptions")
    print("=" * 70 + "\n")

    df = load_2025_draft()
    print(f"Loaded {len(df)} picks from 2025 draft\n")

    analyze_budget_split(df)
    analyze_positional_pricing(df)
    analyze_price_distribution(df)
    analyze_team_tendencies(df)
    analyze_closer_premium(df)
    cross_reference_2026(df)

    print("=" * 70)
    print("  END OF CALIBRATION REPORT")
    print("=" * 70)


if __name__ == "__main__":
    main()
