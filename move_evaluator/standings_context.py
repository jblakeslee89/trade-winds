"""
standings_context.py - Standings position sensitivity for Trade Winds Move Evaluator.

Given the current AYRL standings snapshot, answers:
  - Where does Trade Winds currently rank in each category?
  - If we make this move/trade, how many standings positions do we gain or lose
    in each affected category?
  - What is the net standings point swing?

This module is intentionally stateless: pass the standings dict in from the caller
so it can be used with any year's snapshot.

Rate stat note (AVG, ERA, WHIP):
  These can't be added as raw deltas without knowing the team's current AB/IP.
  We use hard-coded mid-season typical team totals as denominators and flag the
  result as approximate. The direction and rough magnitude are reliable; the
  exact standings shift may be off by one position in edge cases.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

BASE_DIR    = Path(__file__).parent
HISTORY_DIR = BASE_DIR / "data" / "league_history"

MY_TEAM = "Trade Winds"

# CBS Sports -> internal category name map (must match sgp_engine._CBS_CAT_MAP)
_CBS_TO_INTERNAL: dict[str, str] = {
    "BA": "avg", "HR": "hr", "R": "r", "RBI": "rbi", "SB": "sb",
    "ERA": "era", "WHIP": "whip", "W": "w", "K": "k", "S": "sv",
}
_INTERNAL_TO_CBS: dict[str, str] = {v: k for k, v in _CBS_TO_INTERNAL.items()}

# Lower is better for these categories
INVERSE_CATS = {"era", "whip"}

# Rate stats that need special handling (not simple additive)
RATE_CATS = {"avg", "era", "whip"}

# Mid-season team PA/IP estimates used when team context is not provided.
# ~70 games * 9 starters * ~6.7 PA/game per team
DEFAULT_TEAM_PA: int  = 4200
# ~70 games * ~6 IP/game * (9 active pitchers counted per team)
DEFAULT_TEAM_IP: float = 900.0


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class CategoryPosition:
    """A team's current standing in one category."""
    category:      str
    current_rank:  int           # 1 = best
    current_value: float
    gap_to_above:  Optional[float]   # stat gap to the team one rank better (None if rank 1)
    gap_to_below:  Optional[float]   # stat gap to the team one rank worse (None if last)
    above_team:    Optional[str]
    below_team:    Optional[str]
    n_teams:       int
    is_rate_stat:  bool


@dataclass
class StandingsImpact:
    """Projected standings position change in one category from a move or trade."""
    category:         str
    stat_delta:       float          # net stat change (positive = you gain more of this stat)
    rank_before:      int
    rank_after:       int            # estimated post-move rank
    rank_change:      int            # positive = moved toward rank 1 (improved)
    pts_change:       float          # standings points gained (rank_change, capped to realistic range)
    is_approximate:   bool = False   # True for rate stats (AVG, ERA, WHIP)


@dataclass
class StandingsContext:
    """Full standings context for a move or trade."""
    team:                     str
    snapshot_year:            int
    positions:                dict[str, CategoryPosition]   # current positions, keyed by category
    impacts:                  list[StandingsImpact]         # only for categories with a delta
    net_standings_pts_delta:  float                         # sum of pts_change across all impacts
    projection_mode:          str = "full_season"           # "full_season" or "ros"
    caveats:                  list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Standings loading
# ---------------------------------------------------------------------------

def load_current_standings(year: int) -> Optional[dict]:
    """Load AYRL standings JSON for a given year. Returns None if not found."""
    path = HISTORY_DIR / f"standings_{year}.json"
    if not path.exists():
        return None
    with open(path) as f:
        return json.load(f)


def _get_category_rows(standings: dict, category: str) -> Optional[list]:
    """
    Extract the sorted [team, value] list for a category from the standings dict.

    The standings JSON uses CBS-style keys (BA, HR, S ...). We accept both
    internal names (avg, hr, sv ...) and CBS keys.

    Returns a list of [team_name, value] pairs sorted best-first, or None.
    """
    cats = standings.get("categories", {})
    # Try CBS key first
    cbs_key = _INTERNAL_TO_CBS.get(category, category.upper())
    rows = cats.get(cbs_key) or cats.get(category)
    if rows is None:
        return None
    # Normalise to list of [team, value]
    result = []
    for r in rows:
        if isinstance(r, (list, tuple)) and len(r) >= 2:
            result.append([str(r[0]), float(r[1])])
        elif isinstance(r, dict):
            t = r.get("team") or r.get("Team")
            v = r.get("value") or r.get("Value") or r.get("pts") or r.get("val")
            if t is not None and v is not None:
                result.append([str(t), float(v)])
    return result if result else None


# ---------------------------------------------------------------------------
# Position lookup
# ---------------------------------------------------------------------------

def get_category_position(
    team: str,
    category: str,
    standings: dict,
) -> Optional[CategoryPosition]:
    """
    Return the team's current position in a single category.

    Args:
        team:      team name (e.g. "Trade Winds")
        category:  internal category name (e.g. "avg", "hr", "sv")
        standings: loaded standings dict

    Returns:
        CategoryPosition, or None if data is unavailable.
    """
    rows = _get_category_rows(standings, category)
    if rows is None:
        return None

    n = len(rows)
    team_lower = team.lower().strip()
    team_idx = None
    team_val = None

    for i, (t, v) in enumerate(rows):
        if t.lower().strip() == team_lower:
            team_idx = i
            team_val = v
            break

    if team_idx is None:
        return None

    rank = team_idx + 1  # 1-indexed, rows already sorted best-first

    # Gap to above (team at rank-1)
    if team_idx > 0:
        above_team  = rows[team_idx - 1][0]
        above_val   = rows[team_idx - 1][1]
        gap_above   = abs(above_val - team_val)
    else:
        above_team  = None
        gap_above   = None

    # Gap to below (team at rank+1)
    if team_idx < n - 1:
        below_team  = rows[team_idx + 1][0]
        below_val   = rows[team_idx + 1][1]
        gap_below   = abs(team_val - below_val)
    else:
        below_team  = None
        gap_below   = None

    return CategoryPosition(
        category      = category,
        current_rank  = rank,
        current_value = team_val,
        gap_to_above  = gap_above,
        gap_to_below  = gap_below,
        above_team    = above_team,
        below_team    = below_team,
        n_teams       = n,
        is_rate_stat  = category in RATE_CATS,
    )


# ---------------------------------------------------------------------------
# Rank estimation helpers
# ---------------------------------------------------------------------------

def _estimate_new_rank_counting(
    rows: list,
    team: str,
    delta: float,
    category: str,
) -> int:
    """
    For counting stats (HR, R, RBI, SB, W, K, SV), shift the team's value
    by delta and find the new rank.
    """
    team_lower = team.lower().strip()
    # Build a modified copy with the team's new value
    modified = []
    for t, v in rows:
        if t.lower().strip() == team_lower:
            modified.append((t, v + delta))
        else:
            modified.append((t, v))

    # Re-sort: lower is better for inverse cats
    reverse = category not in INVERSE_CATS
    modified.sort(key=lambda x: x[1], reverse=reverse)

    for i, (t, _) in enumerate(modified):
        if t.lower().strip() == team_lower:
            return i + 1  # 1-indexed

    return len(rows) + 1  # fallback: sentinel below last place (team should always be found)


def _estimate_new_rank_avg(
    rows: list,
    team: str,
    player_avg: float,
    player_pa: int,
    team_pa: int,
) -> int:
    """
    Approximate new team AVG after adding (or removing) a player.

    player_pa > 0: adding a player  -> new_avg = (team_avg * team_pa + player_avg * player_pa)
                                                  / (team_pa + player_pa)
    player_pa < 0: removing a player -> new_avg = (team_avg * team_pa - player_avg * abs(player_pa))
                                                   / (team_pa - abs(player_pa))
    """
    team_lower = team.lower().strip()
    team_val   = None
    for t, v in rows:
        if t.lower().strip() == team_lower:
            team_val = v
            break
    if team_val is None:
        return len(rows)

    abs_pa   = abs(player_pa)
    sign     = 1 if player_pa >= 0 else -1
    denom    = team_pa + sign * abs_pa
    if denom <= 0:
        return len(rows)  # degenerate case

    new_avg = (team_val * team_pa + sign * player_avg * abs_pa) / denom

    modified = []
    for t, v in rows:
        if t.lower().strip() == team_lower:
            modified.append((t, new_avg))
        else:
            modified.append((t, v))

    modified.sort(key=lambda x: x[1], reverse=True)  # higher AVG is better

    for i, (t, _) in enumerate(modified):
        if t.lower().strip() == team_lower:
            return i + 1
    return len(rows) + 1  # fallback: sentinel below last place (team should always be found)


def _estimate_new_rank_era_whip(
    rows: list,
    team: str,
    player_rate: float,
    player_ip: float,
    team_ip: float,
    category: str,
) -> int:
    """
    Approximate new team ERA/WHIP after adding (or removing) a pitcher.

    player_ip > 0: adding a pitcher  -> new_rate = (team_rate * team_ip + player_rate * player_ip)
                                                    / (team_ip + player_ip)
    player_ip < 0: removing a pitcher -> new_rate = (team_rate * team_ip - player_rate * abs_ip)
                                                     / (team_ip - abs_ip)
    """
    team_lower = team.lower().strip()
    team_val   = None
    for t, v in rows:
        if t.lower().strip() == team_lower:
            team_val = v
            break
    if team_val is None:
        return len(rows)

    abs_ip = abs(player_ip)
    sign   = 1 if player_ip >= 0 else -1
    denom  = team_ip + sign * abs_ip
    if denom <= 0:
        return len(rows)  # degenerate case

    new_rate = (team_val * team_ip + sign * player_rate * abs_ip) / denom

    modified = []
    for t, v in rows:
        if t.lower().strip() == team_lower:
            modified.append((t, new_rate))
        else:
            modified.append((t, v))

    modified.sort(key=lambda x: x[1], reverse=False)  # lower ERA/WHIP is better

    for i, (t, _) in enumerate(modified):
        if t.lower().strip() == team_lower:
            return i + 1
    return len(rows) + 1  # fallback: sentinel below last place (team should always be found)


# ---------------------------------------------------------------------------
# Core computation
# ---------------------------------------------------------------------------

def compute_position_changes(
    team: str,
    stat_deltas: dict[str, float],
    standings: dict,
    team_context: Optional[dict] = None,
    projection_mode: str = "full_season",
) -> StandingsContext:
    """
    Given a dict of projected stat changes, compute how many standings positions
    the team would move in each affected category and the net standings point swing.

    Args:
        team:            team name (e.g. "Trade Winds")
        stat_deltas:     dict mapping internal category names to net projected deltas.
                         For counting stats (hr, r, rbi, sb, w, k, sv): absolute delta.
                         For rate stats (avg, era, whip): raw projected player rate value
                         (not a delta; the marginal shift is computed here using PA/IP).
                         Special keys for rate stats:
                           "_avg_pa":   projected PA for the player contributing to AVG
                           "_era_ip":   projected IP for the pitcher contributing to ERA
                           "_whip_ip":  projected IP for the pitcher contributing to WHIP
        standings:       loaded standings dict
        team_context:    optional dict with "team_pa" (int) and "team_ip" (float)
                         for rate stat denominator. Uses DEFAULT_TEAM_PA/IP if None.
        projection_mode: "full_season" or "ros" (for display only)

    Returns:
        StandingsContext with per-category positions and impacts.
    """
    year = standings.get("year", 0)

    # Build current positions for all ten categories
    all_cats = ["avg", "hr", "rbi", "r", "sb", "era", "whip", "w", "k", "sv"]
    positions: dict[str, CategoryPosition] = {}
    for cat in all_cats:
        pos = get_category_position(team, cat, standings)
        if pos is not None:
            positions[cat] = pos

    team_pa = (team_context or {}).get("team_pa", DEFAULT_TEAM_PA)
    team_ip = (team_context or {}).get("team_ip", DEFAULT_TEAM_IP)

    impacts: list[StandingsImpact] = []
    caveats: list[str] = []
    rate_stat_warned = False

    for cat, delta in stat_deltas.items():
        if cat.startswith("_"):
            continue  # skip helper keys
        if delta == 0:
            continue

        rows = _get_category_rows(standings, cat)
        if rows is None:
            continue

        pos = positions.get(cat)
        if pos is None:
            continue

        rank_before = pos.current_rank
        is_approx   = False

        # --- Rate stats ---
        if cat == "avg":
            player_avg = float(delta)
            player_pa  = int(stat_deltas.get("_avg_pa", 300))
            if player_pa == 0:
                continue  # no PA context; skip
            # player_pa may be negative (signals net removal after a swap)
            rank_after = _estimate_new_rank_avg(rows, team, player_avg, player_pa, team_pa)
            is_approx  = True
            if not rate_stat_warned:
                caveats.append(
                    "Rate stat impacts (AVG, ERA, WHIP) are approximate: "
                    f"estimated from ~{team_pa} team PA and ~{team_ip:.0f} team IP."
                )
                rate_stat_warned = True

        elif cat in ("era", "whip"):
            player_rate = float(delta)
            ip_key      = f"_{cat}_ip"
            player_ip   = float(stat_deltas.get(ip_key, 0))
            if player_ip == 0:
                continue  # no IP context; skip
            # player_ip may be negative (signals net removal after a swap)
            rank_after  = _estimate_new_rank_era_whip(rows, team, player_rate, player_ip, team_ip, cat)
            is_approx   = True
            if not rate_stat_warned:
                caveats.append(
                    "Rate stat impacts (AVG, ERA, WHIP) are approximate: "
                    f"estimated from ~{team_pa} team PA and ~{team_ip:.0f} team IP."
                )
                rate_stat_warned = True

        # --- Counting stats ---
        else:
            rank_after = _estimate_new_rank_counting(rows, team, delta, cat)

        # Rank change: positive means improved (moved toward rank 1)
        rank_change = rank_before - rank_after
        pts_change  = float(rank_change)  # each position = 1 standings point

        impacts.append(StandingsImpact(
            category       = cat,
            stat_delta     = delta,
            rank_before    = rank_before,
            rank_after     = rank_after,
            rank_change    = rank_change,
            pts_change     = pts_change,
            is_approximate = is_approx,
        ))

    net_pts = sum(imp.pts_change for imp in impacts)

    if projection_mode == "ros":
        caveats.insert(0, "Standings impact uses ROS projections.")
    else:
        caveats.insert(0,
            "Standings impact shows projected position based on full-season projections "
            "from the current standings snapshot."
        )

    return StandingsContext(
        team                    = team,
        snapshot_year           = year,
        positions               = positions,
        impacts                 = impacts,
        net_standings_pts_delta = net_pts,
        projection_mode         = projection_mode,
        caveats                 = caveats,
    )


def summarize_trade_context(
    team: str,
    stat_deltas_out: dict[str, float],
    stat_deltas_in:  dict[str, float],
    standings: dict,
    team_context:    Optional[dict] = None,
    projection_mode: str = "full_season",
) -> StandingsContext:
    """
    Full standings context for a trade: net outgoing and incoming stat deltas
    and compute standings impact.

    For counting stats, net_delta = in - out.
    For rate stats (AVG, ERA, WHIP), we compute a two-step weighted average:
      1. Remove the outgoing player's contribution from the team total.
      2. Add the incoming player's contribution to the resulting team total.
    This correctly captures e.g. trading Skubal (2.90 ERA) for Cease (3.63 ERA)
    as a team ERA worsening, rather than ignoring the outgoing side.

    Args:
        stat_deltas_out: stats leaving your team. Must include helper keys:
                         "_avg_pa" (PA of outgoing hitter), "_era_ip" / "_whip_ip"
                         (IP of outgoing pitcher) so rate stats can be un-weighted.
        stat_deltas_in:  stats arriving on your team (same helper key convention).
        team_context:    optional dict with "team_pa" and "team_ip" overrides.
    """
    net_deltas: dict[str, float] = {}

    counting_cats = {"hr", "r", "rbi", "sb", "w", "k", "sv"}

    # --- Counting stats: net = in - out ---
    for cat in counting_cats:
        in_val  = float(stat_deltas_in.get(cat,  0) or 0)
        out_val = float(stat_deltas_out.get(cat, 0) or 0)
        net     = in_val - out_val
        if net != 0:
            net_deltas[cat] = net

    # --- Rate stats: two-step weighted-average removal then addition ---
    team_pa = (team_context or {}).get("team_pa", DEFAULT_TEAM_PA)
    team_ip = (team_context or {}).get("team_ip", DEFAULT_TEAM_IP)

    # AVG: (team_avg * team_pa - out_avg * out_pa + in_avg * in_pa) / new_team_pa
    # We can't know the actual team AVG here, so we express the net shift as a
    # synthetic "player avg" at a synthetic "player pa" that, when fed into
    # _estimate_new_rank_avg, produces the correct weighted result.
    # Instead, we compute the resulting team AVG directly and pass it as a
    # special "post-trade team avg" via a custom code path in compute_position_changes.
    #
    # Simpler approach that avoids a new code path: combine out and in into a
    # single net PA-weighted AVG delta expressed as (net_avg, net_pa):
    #   net_avg: the AVG of (in_hits - out_hits) / (in_pa - out_pa) if in_pa != out_pa,
    #            or league average if PA nets to zero (no change).
    out_avg = float(stat_deltas_out.get("avg", 0) or 0)
    out_pa  = float(stat_deltas_out.get("_avg_pa", 0) or 0)
    in_avg  = float(stat_deltas_in.get("avg",  0) or 0)
    in_pa   = float(stat_deltas_in.get("_avg_pa",  0) or 0)

    if out_avg > 0 and out_pa > 0 and in_avg > 0 and in_pa > 0:
        # Both sides have a hitter. Use same composite formula as ERA/WHIP:
        #   eff_pa  = in_pa - out_pa
        #   eff_avg = (in_avg * in_pa - out_avg * out_pa) / eff_pa
        # This lets _estimate_new_rank_avg compute:
        #   new_team_avg = (team_avg * team_pa + eff_avg * eff_pa) / (team_pa + eff_pa)
        # which equals the correct two-step result.
        eff_pa = in_pa - out_pa
        if eff_pa == 0:
            net_hits = in_avg * in_pa - out_avg * out_pa
            net_deltas["avg"]     = net_hits / max(in_pa, 1.0)
            net_deltas["_avg_pa"] = in_pa
        else:
            eff_avg = (in_avg * in_pa - out_avg * out_pa) / eff_pa
            net_deltas["avg"]     = eff_avg
            net_deltas["_avg_pa"] = eff_pa   # positive = net add; negative = net remove
    elif in_avg > 0 and in_pa > 0:
        net_deltas["avg"]     = in_avg
        net_deltas["_avg_pa"] = in_pa
    elif out_avg > 0 and out_pa > 0:
        # Dropping a hitter with no replacement
        net_deltas["avg"]     = out_avg
        net_deltas["_avg_pa"] = -out_pa   # negative PA signals removal

    # ERA and WHIP: two-step weighted average.
    # Step 1: remove the outgoing pitcher from the team total.
    # Step 2: add the incoming pitcher to the resulting total.
    # We achieve this by passing the combined computation directly to the rank
    # estimator via a helper approach: compute what new_team_rate would be given
    # team_rate, team_ip, the outgoing pitcher's rate/ip, and the incoming
    # pitcher's rate/ip, then re-express as a single "effective player" that,
    # when applied to the DEFAULT_TEAM_IP denominator, yields the same new rate.
    #
    # new_rate = (team_rate * team_ip - out_rate * out_ip + in_rate * in_ip)
    #            / (team_ip - out_ip + in_ip)
    #
    # We can't know team_rate here, but we CAN pass the two players separately
    # by storing both their individual contributions as a composite rate/ip.
    # The rank estimator applies: (team_rate * team_ip + eff_rate * eff_ip)
    #                             / (team_ip + eff_ip)
    # We set eff_ip = in_ip - out_ip  and solve for eff_rate:
    #   eff_rate * eff_ip = in_rate * in_ip - out_rate * out_ip
    # This is exactly right when eff_ip != 0.
    for cat in ("era", "whip"):
        ip_key   = f"_{cat}_ip"
        out_rate = float(stat_deltas_out.get(cat,    0) or 0)
        out_ip   = float(stat_deltas_out.get(ip_key, 0) or 0)
        in_rate  = float(stat_deltas_in.get(cat,     0) or 0)
        in_ip    = float(stat_deltas_in.get(ip_key,  0) or 0)

        if out_rate > 0 and out_ip > 0 and in_rate > 0 and in_ip > 0:
            # Both sides have pitchers. Compute composite (eff_rate, eff_ip).
            eff_ip = in_ip - out_ip
            if eff_ip == 0:
                # Exact same IP: the net "stat-unit" change is what matters
                net_stat_units = in_rate * in_ip - out_rate * out_ip
                # Use 1 IP as the weight carrier, the rate absorbs the difference
                net_deltas[cat]    = net_stat_units / max(in_ip, 1.0)
                net_deltas[ip_key] = in_ip
            else:
                eff_rate = (in_rate * in_ip - out_rate * out_ip) / eff_ip
                net_deltas[cat]    = eff_rate
                net_deltas[ip_key] = eff_ip   # positive = net add; negative = net remove
        elif in_rate > 0 and in_ip > 0:
            net_deltas[cat]    = in_rate
            net_deltas[ip_key] = in_ip
        elif out_rate > 0 and out_ip > 0:
            # Dropping a pitcher with no replacement
            net_deltas[cat]    = out_rate
            net_deltas[ip_key] = -out_ip   # negative IP signals removal

    return compute_position_changes(
        team            = team,
        stat_deltas     = net_deltas,
        standings       = standings,
        team_context    = team_context,
        projection_mode = projection_mode,
    )


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def format_standings_context(ctx: StandingsContext) -> list[str]:
    """
    Format a StandingsContext as a list of text lines for the evaluator output.

    Returns an empty list if there are no impacts to show.
    """
    if not ctx.impacts:
        return []

    lines = ["", "Standings Position Impact:"]

    # Sort impacts by magnitude (biggest pts_change first)
    sorted_impacts = sorted(ctx.impacts, key=lambda x: abs(x.pts_change), reverse=True)

    for imp in sorted_impacts:
        sign    = "+" if imp.stat_delta >= 0 else ""
        approx  = " [~]" if imp.is_approximate else ""
        arrow   = ""
        if imp.rank_change > 0:
            arrow = f"  up {imp.rank_change}"
        elif imp.rank_change < 0:
            arrow = f"  down {abs(imp.rank_change)}"
        else:
            arrow = "  no change"

        # Format stat delta differently for rate stats vs counting.
        # Rate stat deltas may be composite values (not the literal player rate)
        # when both sides of a trade have rate-stat players. In that case the
        # sign of the rank_change is what matters; show a concise direction label.
        if imp.category == "avg":
            if abs(imp.stat_delta) > 1.0:
                # Composite value from a hitter swap; show direction only
                delta_str = "AVG swap"
            else:
                delta_str = f"{sign}{imp.stat_delta:.3f} AVG"
        elif imp.category in ("era", "whip"):
            cat_upper = imp.category.upper()
            if imp.stat_delta < 0 or abs(imp.stat_delta) > 10:
                # Composite from a pitcher swap; show direction only
                direction = "improves" if imp.rank_change > 0 else "worsens"
                delta_str = f"{cat_upper} {direction}"
            else:
                delta_str = f"{cat_upper} {imp.stat_delta:.2f}"
        else:
            delta_str = f"{sign}{imp.stat_delta:.0f} {imp.category.upper()}"

        # Current rank context
        pos = ctx.positions.get(imp.category)
        rank_ctx = ""
        if pos:
            rank_ctx = f"  (was {pos.current_rank}/{pos.n_teams})"

        pts_str = ""
        if imp.pts_change > 0:
            pts_str = f"  +{imp.pts_change:.0f} pt"
        elif imp.pts_change < 0:
            pts_str = f"  {imp.pts_change:.0f} pt"

        lines.append(
            f"  {imp.category.upper():5s}  rank {imp.rank_before} -> {imp.rank_after}{arrow}{rank_ctx}"
            f"  [{delta_str}]{pts_str}{approx}"
        )

    sign = "+" if ctx.net_standings_pts_delta >= 0 else ""
    lines.append(f"  Net: {sign}{ctx.net_standings_pts_delta:.0f} standings pts")

    return lines


def format_standings_position_summary(ctx: StandingsContext) -> list[str]:
    """
    Format a brief current-position summary for all categories.
    Used in the pickup/drop tab to show where Trade Winds stands right now.
    """
    if not ctx.positions:
        return []

    lines = ["", "Current standings position (all categories):"]
    bat_cats = ["avg", "hr", "rbi", "r", "sb"]
    pit_cats = ["era", "whip", "w", "k", "sv"]

    for label, cats in [("Batting", bat_cats), ("Pitching", pit_cats)]:
        lines.append(f"  {label}:")
        for cat in cats:
            pos = ctx.positions.get(cat)
            if pos is None:
                continue
            above_str = f"  gap to {pos.above_team}: {pos.gap_to_above:.1f}" if pos.above_team and pos.gap_to_above is not None else ""
            below_str = f"  gap to {pos.below_team}: {pos.gap_to_below:.1f}" if pos.below_team and pos.gap_to_below is not None else ""
            lines.append(
                f"    {cat.upper():5s}  rank {pos.current_rank}/{pos.n_teams}"
                f"  {pos.current_value:>9.3f} {above_str}"
            )

    return lines
