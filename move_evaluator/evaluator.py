"""
evaluator.py — Core move evaluation engine for Trade Winds Move Evaluator.

The primary public function is evaluate_move(), which accepts a proposed
roster move and returns a layered EvalResult with:
  - Roto SGP delta (per category + total)
  - Unit value of the player being acquired
  - EV verdict (unit value vs. bid cost)
  - Opponent impact (who else in AYRL wanted this player)
  - Injury risk score (Phase 2 GradientBoosting model via injury_model.py)
  - Playing time confidence (Phase 2 pa_confidence.py: PA/IP discount + tier)
  - NFBC ADP context (where the market prices this player)

Move types supported:
  - pickup:  add player_in, drop player_out (standard FAAB add/drop)
  - drop:    drop only (no acquisition)
  - trade:   multi-player side-by-side comparison

Opponent impact uses NFBC ownership % and the AYRL team unit balances
(from the existing ayrl_tool config) to estimate which AYRL teams would
most likely have bid on the player being acquired.
"""

from __future__ import annotations

import json
import warnings
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path
from typing import Optional

import pandas as pd

from data_fetcher import fetch_nfbc_adp, NFBC_DIR, STATCAST_DIR, IL_DIR
from projections import (
    get_blended_batting, get_blended_pitching, get_player_projection,
    get_blended_batting_ros, get_blended_pitching_ros,
    _true_ros_batting, _true_ros_pitching,
    _normalize_input_name,
)
from sgp_engine import (
    compute_player_sgp,
    compute_batting_sgp_delta,
    compute_pitching_sgp_delta,
    compute_all_unit_values,
    load_or_compute_denominators,
    BATTING_CATS,
    PITCHING_CATS,
)
from league_config import current_year

# Phase 2 models (lazy-loaded on first use)
_injury_model_cache: Optional[object] = None

def _get_injury_model():
    """Lazy-load the Phase 2 InjuryRiskModel (trains from scratch if .pkl missing)."""
    global _injury_model_cache
    if _injury_model_cache is None:
        try:
            from injury_model import InjuryRiskModel
            _injury_model_cache = InjuryRiskModel.load()
        except Exception:
            _injury_model_cache = None
    return _injury_model_cache

BASE_DIR  = Path(__file__).parent
DATA_DIR  = BASE_DIR / "data"
FAAB_SGP_LOG = DATA_DIR / "league_history" / "faab_sgp_log.jsonl"
# One line per evaluation, with everything needed to re-score the verdict
# later: both players, both halves of the blend, the weight, the price.
# weekly_capture.py writes the same record shape for every league move.
EVAL_LOG = DATA_DIR / "league_history" / "move_eval_log.jsonl"

from league_config import MY_TEAM  # noqa: E402

# Path to ayrl_tool config (shares credentials + team balances)
AYRL_CONFIG_PATH = Path.home() / ".ayrl_tool_config.json"

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class PlayerEval:
    """Evaluation result for a single player."""
    name:                str
    side:                str              # 'batting' or 'pitching'
    total_sgp:           float
    unit_value:          float
    sgp_by_cat:          dict[str, float] = field(default_factory=dict)
    projected_pa:        Optional[int]   = None
    projected_ip:        Optional[float] = None
    adjusted_pa:         Optional[int]   = None   # Phase 2: after injury discount
    adjusted_ip:         Optional[float] = None   # Phase 2: after injury discount
    avg_bat_order:       Optional[float] = None
    injury_risk_score:   Optional[float] = None   # 0-10 (Phase 2 GBM model)
    injury_risk_label:   str             = ""     # "Low"/"Moderate"/"Elevated"/"High"/"Severe"
    pt_confidence:       Optional[float] = None   # 0-100 playing time confidence score
    pt_confidence_tier:  str             = ""     # "High"/"Moderate"/"Low"/"Speculative"
    pt_factors:          list[str]       = field(default_factory=list)
    il_stints:           int             = 0
    nfbc_adp:            Optional[float] = None
    nfbc_ownership:      Optional[float] = None  # percent
    prospect_fv:         Optional[int]   = None  # 20-80 FV grade, if minor leaguer
    is_prospect:         bool            = False
    closer_role:         str             = ""     # "Closer", "1st in Line", "2nd in Line", etc.
    closer_rank:         Optional[int]   = None   # Closer Monkey overall rank (1 = top)
    closer_committee:    bool            = False   # True if team uses committee
    closer_team:         str             = ""      # team abbreviation from Closer Monkey
    closer_adj:          float           = 0.0     # unit value adjustment from closer role
    raw_projection:      dict            = field(default_factory=dict)
    # Move value (move_value.py): ROS projection blended with current pace,
    # closer role applied. This is what verdicts and max bids use.
    value_sgp:           Optional[float] = None
    value_sgp_by_cat:    dict            = field(default_factory=dict)
    pace_weight:         float           = 0.0
    ytd_sample:          float           = 0.0
    ros_sgp:             Optional[float] = None   # projection half of the blend
    pace_sgp:            Optional[float] = None   # current-pace half (None = no YTD line)
    status_flags:        list[str]       = field(default_factory=list)


@dataclass
class OpponentImpact:
    """Estimated impact on a specific AYRL opponent."""
    team_name:      str
    units_remaining: Optional[int]
    roster_need:    str    # e.g., "weak in SB, needs OF"
    likely_to_bid:  bool
    estimated_bid:  Optional[int] = None   # Phase 3 model
    can_afford_p50: bool = True            # budget covers market clearing p50


@dataclass
class EvalResult:
    """Full layered result from evaluate_move()."""
    move_type:          str   # 'pickup', 'drop', 'trade'
    player_in:          Optional[PlayerEval]
    player_out:         Optional[PlayerEval]
    sgp_delta:          dict[str, float]    # per-category + total_sgp_delta
    bid_cost:           Optional[int]       # AYRL units you're bidding
    unit_value_in:      float               # what player_in is worth
    unit_value_out:     float               # what player_out is worth (0 if no drop)
    ev_units:           Optional[float]     # value_in - value_out - bid_cost
    ev_verdict:         str                 # "Positive EV", "Negative EV", "Fair value", "N/A"
    opponent_impacts:   list[OpponentImpact] = field(default_factory=list)
    projection_mode:    str                 = "full_season"  # "full_season" or "ros"
    summary_lines:      list[str]           = field(default_factory=list)
    warnings:           list[str]           = field(default_factory=list)
    # Marginal standings points (primary verdict dimension; standings_points.py)
    marginal_pts:        Optional[float]    = None  # net projected roto pt swing
    marginal_cat_deltas: dict[str, float]   = field(default_factory=dict)
    standings_verdict:   str                = "N/A" # headline verdict
    best_alternative:    Optional[dict]     = None  # wire counterfactual
    replacement_fills:   list[str]          = field(default_factory=list)
    cat_leverage:        dict[str, dict]    = field(default_factory=dict)
    # {cat: {sgp_delta, points_delta, leverage_class}} for UI coloring
    # Headline verdict from the blended SGP delta (2026 audit: marginal points
    # were right less often than raw SGP when the two disagreed, 29% vs 45%).
    verdict:             str                = "N/A"
    sgp_per_unit:        Optional[float]    = None  # lambda: SGP one unit buys now
    max_bid:             Optional[int]      = None  # worth paying for player_in
    excess_sgp:          Optional[float]    = None  # player_in over best free alternative
    alt_value:           Optional[dict]     = None  # {"player", "value_sgp"}
    bid_reference:       Optional[dict]     = None  # move_value.bid_reference
    # Free agents at player_in's side ranked by rest-of-season value, with
    # player_in's place among them. Ranking pickups is where the tool has
    # measured skill (Spearman 0.40 to 0.44 with results in 2026).
    pickup_ranking:      list[dict]         = field(default_factory=list)
    pickup_rank:         Optional[int]      = None  # 1 = better than every free agent listed
    early_season:        bool               = False # edge estimates too weak to lead with
    ytd_age_days:        Optional[int]      = None  # how stale the year-to-date stats are


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _load_ayrl_team_balances() -> dict[str, dict]:
    """Load team unit balances from the ayrl_tool config file."""
    if AYRL_CONFIG_PATH.exists():
        try:
            with open(AYRL_CONFIG_PATH) as f:
                config = json.load(f)
            # Dashboard saves under "balances", legacy code used "team_balances"
            return config.get("balances", config.get("team_balances", {}))
        except Exception:
            pass
    return {}


def _load_nfbc_adp_cache() -> pd.DataFrame:
    """Load the most recent NFBC ADP snapshot."""
    files = sorted(NFBC_DIR.glob("nfbc_adp_*.csv"), reverse=True)
    if not files:
        return pd.DataFrame()
    try:
        return pd.read_csv(files[0])
    except Exception:
        return pd.DataFrame()


# Cache: year -> {normalized name: {"pa", "ip", "age"}} or None (files missing)
def _lookup_nfbc(player_name: str, adp_df: pd.DataFrame) -> tuple[Optional[float], Optional[float]]:
    """
    Look up a player's NFBC ADP and ownership %.

    Returns (adp, ownership_pct) or (None, None) if not found.
    Uses accent-normalized matching so "Jose Ramirez" matches "José Ramírez".
    """
    if adp_df.empty:
        return None, None

    norm_input = _normalize_input_name(player_name)
    name_col = next(
        (c for c in adp_df.columns if "name" in c.lower() or "player" in c.lower()),
        None,
    )
    if name_col is None:
        return None, None

    match = adp_df[adp_df[name_col].apply(_normalize_input_name) == norm_input]
    if match.empty:
        # Partial match fallback (accent-normalized)
        name_lower = player_name.lower().strip()
        match = adp_df[adp_df[name_col].astype(str).str.lower().str.contains(name_lower, na=False)]
    if match.empty:
        return None, None

    row = match.iloc[0]

    adp_col = next((c for c in adp_df.columns if "adp" in c.lower()), None)
    own_col = next((c for c in adp_df.columns if "own" in c.lower() or "%" in c.lower()), None)

    adp = float(row[adp_col]) if adp_col and pd.notna(row.get(adp_col)) else None
    own = float(str(row[own_col]).replace("%", "")) if own_col and pd.notna(row.get(own_col)) else None
    return adp, own


def _load_batting_order_data(year: Optional[int] = None) -> pd.DataFrame:
    """Load cached batting order history (default: last completed season)."""
    year = year or current_year() - 1
    path = STATCAST_DIR / f"batting_order_{year}.csv"
    if path.exists():
        return pd.read_csv(path)
    return pd.DataFrame()


def _load_il_summary(year: Optional[int] = None) -> pd.DataFrame:
    """Load cached IL history and return per-player summary (default: last completed season)."""
    year = year or current_year() - 1
    from data_fetcher import compute_il_summary
    path = IL_DIR / f"il_{year}.csv"
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_csv(path)
    return compute_il_summary(df)


def _injury_risk_score_phase2(
    player_name:  str,
    il_summary:   pd.DataFrame,
    position:     Optional[str] = None,
    projected_pa: Optional[int] = None,
    projected_ip: Optional[float] = None,
    age:          Optional[int] = None,
) -> tuple[float, str, int]:
    """
    Phase 2 injury risk scoring via the GradientBoosting model in injury_model.py.

    Features used: IL stints, days since last IL, position, projected PA/IP, age.
    Falls back to simple rule-based scoring if the model fails to load.

    Returns (risk_score, risk_label, il_stints).
    """
    model = _get_injury_model()
    if model is not None:
        try:
            from injury_model import score_from_il_summary
            return score_from_il_summary(
                model        = model,
                player_name  = player_name,
                il_summary   = il_summary,
                position     = position,
                projected_pa = projected_pa,
                projected_ip = projected_ip,
                age          = age,
            )
        except Exception as e:
            warnings.warn(
                f"[injury_model] Phase 2 model failed for '{player_name}': {e}. "
                "Falling back to rule-based scoring.",
                stacklevel=3,
            )

    # Fallback: simple rule-based (used when Phase 2 model fails to load)
    if il_summary is None or il_summary.empty:
        return 3.0, "Moderate", 0
    match = il_summary[
        il_summary["player_name"].astype(str).str.lower().str.strip()
        == player_name.lower().strip()
    ]
    if match.empty:
        return 2.0, "Low", 0
    stints = int(match.iloc[0].get("il_stints", 0))
    score_map = {0: 1.0, 1: 3.0, 2: 5.5, 3: 7.5}
    score = score_map.get(min(stints, 3), 8.5)
    # Use same label thresholds as injury_model.py to stay consistent
    if score < 2.5:
        label = "Low"
    elif score < 4.5:
        label = "Moderate"
    elif score < 6.5:
        label = "Elevated"
    elif score < 9.0:
        label = "High"
    else:
        label = "Severe"
    return score, label, stints


def _scale_projection_to_adjusted_pt(
    proj: dict,
    adjusted_pa: Optional[int],
    adjusted_ip: Optional[float],
    side: str,
) -> dict:
    """
    Return a copy of a projection dict with counting stats scaled to the
    Phase 2 adjusted PA/IP (after injury discount).

    Rate stats (AVG, ERA, WHIP) are not scaled; they represent per-PA/IP rates
    and don't change when playing time changes. Only counting stats scale.

    Batting counting stats: HR, RBI, R, SB, H, BB, SO
    Pitching counting stats: W, K, SV, HLD, BB, ER

    If no adjusted value is available (player not found in Phase 2 model, or
    adjusted == raw), returns the original dict unchanged.
    """
    proj = dict(proj)  # shallow copy so we don't mutate the original

    if side == "batting":
        raw_pa = float(proj.get("pa", 0) or 0)
        adj_pa = float(adjusted_pa) if adjusted_pa is not None else raw_pa
        if raw_pa > 0 and adj_pa != raw_pa:
            scale = adj_pa / raw_pa
            for col in ("hr", "rbi", "r", "sb", "h", "bb", "so"):
                if col in proj and proj[col] is not None:
                    try:
                        proj[col] = float(proj[col]) * scale
                    except (TypeError, ValueError):
                        pass
            proj["pa"] = adj_pa

    elif side == "pitching":
        raw_ip = float(proj.get("ip", 0) or 0)
        adj_ip = float(adjusted_ip) if adjusted_ip is not None else raw_ip
        if raw_ip > 0 and adj_ip != raw_ip:
            scale = adj_ip / raw_ip
            for col in ("w", "k", "sv", "hld", "bb", "er"):
                if col in proj and proj[col] is not None:
                    try:
                        proj[col] = float(proj[col]) * scale
                    except (TypeError, ValueError):
                        pass
            proj["ip"] = adj_ip

    return proj


def _ev_verdict(ev_units: Optional[float]) -> str:
    """Price verdict: max bid minus the bid, in units (move_value.max_bid)."""
    if ev_units is None:
        return "N/A"
    if ev_units >= 1:
        return "Positive EV"
    if ev_units <= -1:
        return "Negative EV"
    return "Fair value"


# Marginal-standings-points verdict bands (the primary verdict since the
# July 2026 methodology upgrade). Rationale for the band choice:
#   |delta| < 0.5 pt : inside projection noise; a move that cannot plausibly
#                      shift a category rank is standings-neutral no matter
#                      how much raw SGP it carries (the locked-into-3rd-in-
#                      saves problem).
#   >= +0.5 pt       : credibly flips at least a coin-toss category rank.
#   >= +2.0 pt       : flips two ranks or more; a clear standings move.
#   Negative side mirrored.
# Price stays a separate dimension: a standings-positive pickup whose EV
# (unit value in - out - bid) is below -3 units still warns on price.

def _standings_verdict(marginal_pts: Optional[float],
                       ev_units: Optional[float] = None) -> str:
    if marginal_pts is None:
        return "N/A"
    if marginal_pts >= 2.0:
        v = "Strong standings gain"
    elif marginal_pts >= 0.5:
        v = "Positive standings impact"
    elif marginal_pts <= -2.0:
        v = "Major standings loss"
    elif marginal_pts <= -0.5:
        v = "Negative standings impact"
    else:
        v = "Negligible standings impact"
    if ev_units is not None and marginal_pts > -0.5 and ev_units < -3:
        v += ", price warning"
    return v


# ---------------------------------------------------------------------------
# Closer role value adjustment
# ---------------------------------------------------------------------------
# Closer Monkey intelligence tells us about saves-opportunity security that
# static projections may not capture. A ranked closer (#1-10) has a more
# certain saves stream than #40. A 1st-in-line (CL2) has handcuff upside:
# if the closer goes down, they inherit 20-30 saves. CL3 has that upside
# but behind another guy.
#
# The adjustment is additive to unit value, NOT a projection modifier,
# because we want the raw SGP to remain tied to the projection system.
# This premium/discount is labeled separately so the user sees why.
#
# Committee situations apply a discount: the closer role is shared, so
# projected saves are less secure.

_CLOSER_ROLE_ADJUSTMENTS: dict[str, float] = {
    "Closer":       0.0,   # base projection already reflects closer role
    "1st in Line":  0.5,   # handcuff upside; 2026 first-in-line averaged 1.9 saves after Jul 4
    "2nd in Line":  0.5,   # smaller handcuff upside (further from the role)
    "Sleeper":      0.5,   # speculative saves upside
    "IL Stash":     1.0,   # injured closer who could return to the role
    "Ranked":       0.0,   # ranked but not in a depth chart role
}

# Committee discount: applied to closers in committee situations.
# Their projected saves are less secure than a locked-in closer.
_COMMITTEE_DISCOUNT = -1.5

# Rank-based premium for top closers (Closer Monkey ranking 1-50).
# Top-10 closers get a small premium reflecting role security.
def _closer_rank_premium(rank: Optional[int]) -> float:
    """Small premium for highly ranked closers (top 10 get up to +2 units)."""
    if not rank or rank <= 0:
        return 0.0
    if rank <= 5:
        return 2.0
    if rank <= 10:
        return 1.5
    if rank <= 20:
        return 1.0
    if rank <= 35:
        return 0.5
    return 0.0


def _compute_closer_adjustment(closer_role: str, closer_rank: Optional[int],
                                closer_committee: bool) -> float:
    """
    Compute the total unit value adjustment for a player's closer role.
    Returns the adjustment (can be positive or negative).
    """
    adj = _CLOSER_ROLE_ADJUSTMENTS.get(closer_role, 0.0)
    adj += _closer_rank_premium(closer_rank)
    if closer_committee and closer_role == "Closer":
        adj += _COMMITTEE_DISCOUNT
    return adj


def _sgp_verdict(total_sgp: Optional[float], swap: bool = False) -> str:
    """Headline verdict on the blended rest-of-season SGP delta.

    About one SGP is one standings point. Realized swap results within
    +/-0.25 SGP were coin flips in 2026, so the neutral band is +/-0.3.

    `swap` marks an add paired with a drop. For those a negative reading is
    "Not confirmed", never a loss: on league swaps from 2021 to 2026 a
    negative reading was right about half the time (54%), while 56% of all
    swaps came out ahead (audit/2026/six_season). Managers drop players for
    reasons the numbers do not carry. A straight drop or a trade keeps the
    loss wording, because there the SGP given up is the whole question.
    """
    if total_sgp is None:
        return "N/A"
    if total_sgp >= 1.0:
        return "Clear gain"
    if total_sgp >= 0.3:
        return "Small gain"
    if total_sgp <= -0.3 and swap:
        return "Not confirmed"
    if total_sgp <= -1.0:
        return "Clear loss"
    if total_sgp <= -0.3:
        return "Small loss"
    return "Toss-up"


def _attach_value(p: "PlayerEval", use_ros: bool, year: int,
                  denominators: dict, today: Optional[_date] = None) -> None:
    """Fill p.value_sgp*: ROS line (injury-adjusted), closer role, pace blend."""
    from move_value import (apply_closer_role, blend_sgp, pace_ros_line,
                            pace_weight, ytd_asof, ytd_line)
    from league_config import season_fraction_remaining
    today = today or _date.today()
    line = _scale_projection_to_adjusted_pt(
        p.raw_projection, p.adjusted_pa, p.adjusted_ip, p.side)
    remaining = season_fraction_remaining(year, today) if use_ros else 1.0
    if p.side == "pitching" and p.closer_role:
        line = apply_closer_role(line, p.closer_role, remaining, p.closer_committee)
    w, pace = 0.0, None
    if use_ros and 0.02 < remaining < 0.98:
        ytd = ytd_line(p.name, p.side, year)
        p.ytd_sample = float((ytd or {}).get("pa" if p.side == "batting" else "ip", 0.0))
        w = pace_weight(p.side, p.ytd_sample)
        pace = pace_ros_line(ytd, p.side, year, today, asof=ytd_asof(year, p.side))
    blended = blend_sgp(line, pace, w, p.side, denominators)
    p.pace_weight = w
    p.value_sgp = round(blended["total_sgp"], 3)
    p.value_sgp_by_cat = {k: v for k, v in blended.items() if k != "total_sgp"}
    # Both halves of the blend are kept so a logged evaluation can be
    # re-scored later with a different weight.
    p.ros_sgp = round(blend_sgp(line, None, 0.0, p.side, denominators)["total_sgp"], 3)
    p.pace_sgp = (round(blend_sgp(pace, None, 0.0, p.side, denominators)["total_sgp"], 3)
                  if pace is not None else None)
    if w > 0 and pace is not None:
        ros_total = p.ros_sgp
        pace_total = p.pace_sgp
        if ros_total > 1.0 and pace_total < 0.5 * ros_total:
            p.status_flags.append(
                f"Producing well below projection: pace {pace_total:.1f} SGP rest of "
                f"season vs projection {ros_total:.1f}. Check for injury, demotion or "
                f"a lost role; pace weighs {w:.0%} in this verdict.")
        elif pace_total > 1.5 * max(ros_total, 0.5) and pace_total - ros_total > 1.0:
            p.status_flags.append(
                f"Producing well above projection: pace {pace_total:.1f} SGP vs "
                f"projection {ros_total:.1f}; pace weighs {w:.0%} in this verdict.")


def _rank_free_agents(year: int, side: str, exclude: list[str],
                      use_ros: bool, denominators: dict,
                      top_n: int = 15) -> list[dict]:
    """Free agents on one side, valued like player_in and sorted best first.

    Takes the top free agents by season SGP (standings_points.get_fa_lines)
    and re-values each with the same ROS + pace blend. Returns
    [{"player", "value_sgp"}], empty when the wire list is missing.
    """
    try:
        import standings_points as _sp
        fa_hit, fa_pit = _sp.get_fa_lines(year)
    except Exception:
        return []
    pool = fa_hit if side == "batting" else fa_pit
    excl = {_normalize_input_name(n) for n in exclude if n}
    ranked: list[dict] = []
    for fa in pool[:top_n * 2]:
        name = fa.get("_name", "")
        if not name or _normalize_input_name(name) in excl:
            continue
        pe = evaluate_player(name, denominators=denominators, use_ros=use_ros, year=year)
        if pe is None or pe.side != side:
            continue
        _attach_value(pe, use_ros, year, denominators)
        ranked.append({"player": name, "value_sgp": pe.value_sgp or 0.0})
        if len(ranked) >= top_n:
            break
    ranked.sort(key=lambda r: -r["value_sgp"])
    return ranked


def _best_free_alternative(year: int, side: str, exclude: list[str],
                           use_ros: bool, denominators: dict,
                           top_n: int = 15) -> Optional[dict]:
    """Best available free agent on the same side, or None when the wire
    list is missing (see _rank_free_agents)."""
    ranked = _rank_free_agents(year, side, exclude, use_ros, denominators, top_n)
    return ranked[0] if ranked else None


def _early_season(year: int) -> bool:
    try:
        from move_value import early_season
        return bool(early_season(year))
    except Exception:
        return False


def _resolve_use_ros(use_ros: Optional[bool], year: int) -> bool:
    """Default to rest-of-season projections whenever the season is on."""
    if use_ros is not None:
        return bool(use_ros)
    from move_value import in_season
    return in_season(year)


# ---------------------------------------------------------------------------
# Player evaluation
# ---------------------------------------------------------------------------

def _season_fraction_remaining(
    today: Optional[_date] = None,
    year: Optional[int] = None,
) -> float:
    """
    Approximate fraction of the MLB regular season remaining, in [0.05, 1.0].

    Uses the season window from league_config. Used to scale the absolute
    PA/IP thresholds in pa_confidence.py when evaluating with rest-of-season
    projections.
    """
    from league_config import season_fraction_remaining
    today = today or _date.today()
    yr = year or today.year
    return max(0.05, min(1.0, season_fraction_remaining(yr, today)))


def evaluate_player(
    player_name: str,
    all_unit_values: Optional[pd.DataFrame] = None,
    nfbc_df: Optional[pd.DataFrame] = None,
    bo_df: Optional[pd.DataFrame] = None,
    il_summary: Optional[pd.DataFrame] = None,
    denominators: Optional[dict] = None,
    use_ros: bool = False,
    year: Optional[int] = None,
) -> Optional[PlayerEval]:
    """
    Build a full PlayerEval for one player.

    Loads shared data lazily if not passed in (pass it in when evaluating
    multiple players to avoid redundant I/O).
    """
    proj = get_player_projection(player_name, use_ros=use_ros)
    if proj is None:
        return None

    if denominators is None:
        denominators = load_or_compute_denominators()

    side = "pitching" if proj.get("_side") == "pitching" or (
        "era" in proj and "hr" not in proj
    ) else "batting"

    sgp = compute_player_sgp(proj, denominators, side=side)

    # Unit value from precomputed table or compute fresh
    unit_value = 0.0
    if all_unit_values is not None and not all_unit_values.empty:
        pn_col = "player_name"
        if pn_col in all_unit_values.columns:
            norm_input = _normalize_input_name(player_name)
            row = all_unit_values[
                all_unit_values[pn_col].apply(_normalize_input_name)
                == norm_input
            ]
            if not row.empty:
                unit_value = float(row.iloc[0].get("unit_value", 0.0))

    # NFBC ADP
    if nfbc_df is None:
        nfbc_df = _load_nfbc_adp_cache()
    nfbc_adp, nfbc_own = _lookup_nfbc(player_name, nfbc_df)

    # Batting order
    avg_bat_order = None
    if bo_df is None:
        bo_df = _load_batting_order_data()
    # Batting order data uses batter ID; full join requires a player ID
    # crosswalk (MLBAM ID). Stubbed — data is loaded but match deferred.
    # avg_bat_order = _match_batting_order(player_name, bo_df)

    # Playing time
    pa  = int(proj.get("pa",  0) or 0)
    ip  = float(proj.get("ip", 0) or 0)
    gs  = int(proj.get("gs",  0) or 0)
    g   = int(proj.get("g",   0) or 0)
    # Extract position only from the "position" column; never fall back to team.
    # Team abbreviations (LAD, NYY) look like positions to injury_model.py but
    # are not in POSITION_RISK and would silently receive the default risk tier.
    _KNOWN_POSITIONS = {
        "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "OF", "IF",
        "DH", "UT", "SP", "RP", "CL", "P",
    }
    pos_raw = str(proj.get("position", "") or "").strip().upper()
    # Some Fangraphs CSVs use slash-separated multi-position strings (e.g. "SS/2B")
    pos_parts = [p.strip() for p in pos_raw.replace("-", "/").split("/")]
    valid_parts = [p for p in pos_parts if p in _KNOWN_POSITIONS]
    pos = valid_parts[0] if valid_parts else None

    # Injury risk (Phase 2 GradientBoosting model)
    if il_summary is None:
        il_summary = _load_il_summary()
    risk_score, risk_label, il_stints = _injury_risk_score_phase2(
        player_name  = player_name,
        il_summary   = il_summary,
        position     = pos,
        projected_pa = pa if pa > 0 else None,
        projected_ip = ip if ip > 0 else None,
        age          = None,  # age crosswalk not yet available; model handles None
    )

    # ROS projections carry partial-season volumes; scale the PA/IP tier
    # thresholds by the fraction of the season left so a July ROS line
    # isn't judged against full-season cutoffs. Full-season evaluation
    # measures the whole season (window 1.0).
    season_frac = _season_fraction_remaining(year=year) if use_ros else 1.0

    # Real-outcome IL probability over the same window, from the IL panel
    # (injury_model.il_probability). Feeds the RESIDUAL injury discount in
    # pa_confidence: only risk beyond the league-average durability that
    # projections already embed reduces expected volume.
    il_prob = None
    try:
        from injury_model import il_probability
        il_prob = il_probability(
            player_name,
            side            = side,
            window_fraction = season_frac,
            position        = pos,
        )
    except Exception:
        il_prob = None  # pa_confidence falls back to its risk-score residual

    # Playing time confidence (Phase 2 pa_confidence.py)
    try:
        from pa_confidence import assess_playing_time
        pt_conf = assess_playing_time(
            side              = side,
            projected_pa      = pa if pa > 0 else None,
            projected_ip      = ip if ip > 0 else None,
            avg_bat_order     = avg_bat_order,
            gs                = gs if gs > 0 else None,
            g                 = g  if g  > 0 else None,
            injury_risk_score = risk_score,
            position          = pos,
            season_fraction_remaining = season_frac,
            il_prob           = il_prob,
        )
        adj_pa  = pt_conf.adjusted_pa
        adj_ip  = pt_conf.adjusted_ip
        pt_tier = pt_conf.confidence_tier
        pt_score = pt_conf.confidence_score
        pt_factors = pt_conf.factors
    except Exception:
        adj_pa   = pa  if pa > 0 else None
        adj_ip   = ip  if ip > 0 else None
        pt_tier  = ""
        pt_score = None
        pt_factors = []

    cats = BATTING_CATS if side == "batting" else PITCHING_CATS
    sgp_by_cat = {c: sgp.get(c, 0.0) for c in cats}

    # Closer Monkey role lookup + value adjustment (pitchers only)
    cl_role = ""
    cl_rank = None
    cl_committee = False
    cl_team = ""
    cl_adj = 0.0
    if side == "pitching":
        try:
            from closer_monkey import get_closer_role as _get_closer_role
            from league_config import get_league_config as _get_lc
            eligible = _get_lc(year).eligible_mlb_teams if year else None
            cr = _get_closer_role(player_name, eligible_teams=eligible)
            if cr:
                cl_role = cr.role
                cl_rank = cr.rank if cr.rank else None
                cl_committee = cr.committee
                cl_team = cr.team
                cl_adj = _compute_closer_adjustment(cl_role, cl_rank, cl_committee)
                unit_value = max(0.0, unit_value + cl_adj)
        except Exception:
            pass

    return PlayerEval(
        name                = player_name,
        side                = side,
        total_sgp           = sgp["total_sgp"],
        unit_value          = unit_value,
        sgp_by_cat          = sgp_by_cat,
        projected_pa        = pa if pa > 0 else None,
        projected_ip        = ip if ip > 0 else None,
        adjusted_pa         = adj_pa,
        adjusted_ip         = adj_ip,
        avg_bat_order       = avg_bat_order,
        injury_risk_score   = risk_score,
        injury_risk_label   = risk_label,
        pt_confidence       = pt_score,
        pt_confidence_tier  = pt_tier,
        pt_factors          = pt_factors,
        il_stints           = il_stints,
        nfbc_adp            = nfbc_adp,
        nfbc_ownership      = nfbc_own,
        closer_role         = cl_role,
        closer_rank         = cl_rank,
        closer_committee    = cl_committee,
        closer_team         = cl_team,
        closer_adj          = cl_adj,
        raw_projection      = {k: v for k, v in proj.items() if not k.startswith("_")},
    )


# ---------------------------------------------------------------------------
# Roster need helper (Phase 4A)
# ---------------------------------------------------------------------------

# Cache: year -> dict[team_name, TeamProfile]  (avoids reloading on every call)
_profile_cache: dict[int, Optional[dict]] = {}


def _roster_need_for_team(team: str, player_side: str, year: int) -> str:
    """
    Return a human-readable roster need string for an opponent team,
    sourced from the cached TeamProfile built by team_profile.py.

    Falls back to the generic position-depth string when:
      - No roster data has been scraped yet for this year
      - The team is not found in the profiles
      - team_profile.py raises any exception (graceful degradation)
    """
    global _profile_cache

    if year not in _profile_cache:
        try:
            from team_profile import get_or_build_profiles
            _profile_cache[year] = get_or_build_profiles(year)
        except Exception:
            _profile_cache[year] = None

    profiles = _profile_cache.get(year)
    if not profiles:
        # No profiles available yet; use generic fallback
        return f"{'OF/1B' if player_side == 'batting' else 'SP/RP'} depth"

    team_lower = team.lower().strip()
    profile = next(
        (p for n, p in profiles.items() if n.lower().strip() == team_lower),
        None,
    )

    try:
        from team_profile import roster_need_str
        return roster_need_str(profile, player_side)
    except Exception:
        return f"{'OF/1B' if player_side == 'batting' else 'SP/RP'} depth"


def invalidate_roster_profile_cache() -> None:
    """
    Clear the in-process roster profile cache.
    Call this after a successful roster refresh so the next evaluation
    picks up the newly built profiles.
    """
    global _profile_cache
    _profile_cache.clear()


# ---------------------------------------------------------------------------
# Opponent impact
# ---------------------------------------------------------------------------

def assess_opponent_impact(
    player_in: PlayerEval,
    team_balances: Optional[dict] = None,
    nfbc_df: Optional[pd.DataFrame] = None,
    active_teams: Optional[list[str]] = None,
    bid_ref: Optional[dict] = None,
) -> list[OpponentImpact]:
    """
    Opponents who could outbid Trade Winds for player_in, most units first.

    No bid model beat the historical median in the 2026 audit, and late big
    bids came from teams that saved units (units remaining alone ranked bids
    over 20 at AUC 0.88). A team is a likely bidder when it can cover the
    typical paid bid for this slot (bid_ref["slot_median"], floor 3 units).
    """
    if team_balances is None:
        team_balances = _load_ayrl_team_balances()

    if active_teams is None:
        active_teams = list(team_balances.keys())

    floor = max(3.0, float((bid_ref or {}).get("slot_median") or 3.0))
    out = []
    for team in active_teams:
        units_left = (team_balances.get(team) or {}).get("units")
        try:
            units_left = int(units_left) if units_left is not None else None
        except (TypeError, ValueError):
            units_left = None
        out.append(OpponentImpact(
            team_name=team, units_remaining=units_left,
            roster_need=_roster_need_for_team(team, player_in.side, _date.today().year),
            likely_to_bid=units_left is None or units_left >= floor,
            estimated_bid=None, can_afford_p50=units_left is None or units_left >= floor,
        ))
    out.sort(key=lambda o: -(o.units_remaining if o.units_remaining is not None else -1))
    return out



# ---------------------------------------------------------------------------
# Summary text builder
# ---------------------------------------------------------------------------

def _format_sgp_line(delta: dict, side: str) -> str:
    cats = BATTING_CATS if side == "batting" else PITCHING_CATS
    parts = []
    for cat in cats:
        val = delta.get(cat, 0.0)
        sign = "+" if val >= 0 else ""
        parts.append(f"{cat.upper()}: {sign}{val:.2f}")
    total = delta.get("total_sgp_delta", 0.0)
    sign  = "+" if total >= 0 else ""
    return "  " + "  ".join(parts) + f"  |  Net: {sign}{total:.2f} SGP pts"


def _append_player_detail_lines(lines: list[str], p: "PlayerEval") -> None:
    """Append Phase 2 player detail lines (PA/IP, injury risk, PT confidence, ADP)."""
    # Projected vs. adjusted PA/IP
    if p.projected_pa:
        adj_str = (
            f" -> {p.adjusted_pa} adj."
            if p.adjusted_pa is not None and p.adjusted_pa != p.projected_pa
            else ""
        )
        lines.append(f"  Projected PA:  {p.projected_pa}{adj_str}")
    if p.projected_ip:
        adj_str = (
            f" -> {p.adjusted_ip:.1f} adj."
            if p.adjusted_ip is not None and abs(p.adjusted_ip - p.projected_ip) > 0.5
            else ""
        )
        lines.append(f"  Projected IP:  {p.projected_ip:.1f}{adj_str}")

    if p.avg_bat_order:
        lines.append(f"  Avg bat order: {p.avg_bat_order:.1f}")

    # Injury risk (Phase 2)
    if p.injury_risk_score is not None:
        label_str = f"  [{p.injury_risk_label}]" if p.injury_risk_label else ""
        stints_str = f"  ({p.il_stints} IL stint{'s' if p.il_stints != 1 else ''})" if p.il_stints else ""
        lines.append(f"  Injury risk:   {p.injury_risk_score:.1f}/10{label_str}{stints_str}")


    if p.nfbc_adp:
        own_str = f"  /  {p.nfbc_ownership:.0f}% owned" if p.nfbc_ownership else ""
        lines.append(f"  NFBC ADP:      {p.nfbc_adp:.1f}{own_str}")

    # Closer role intelligence (Closer Monkey)
    if p.closer_role:
        comm_str = " (committee)" if p.closer_committee else ""
        rank_str = f"  Ranked #{p.closer_rank}" if p.closer_rank else ""
        adj_str = ""
        if p.closer_adj != 0:
            sign = "+" if p.closer_adj > 0 else ""
            adj_str = f"  [{sign}{p.closer_adj:.1f} units adj.]"
        lines.append(f"  Closer role:   {p.closer_role}{comm_str}{rank_str}{adj_str}")


def _value_line(p: "PlayerEval") -> str:
    if p.value_sgp is None:
        return ""
    pace = (f", {p.pace_weight:.0%} weight on current pace ({p.ytd_sample:.0f} "
            f"{'PA' if p.side == 'batting' else 'IP'} so far)") if p.pace_weight > 0 else ""
    return f"  Rest-of-season value: {p.value_sgp:+.2f} SGP{pace}"


def _verdict_note(result: EvalResult) -> str:
    """One line on how far to trust a swap verdict, from the 2026 record."""
    if not (result.player_in and result.player_out and result.move_type == "pickup"):
        return ""
    from move_value import (SWAP_BASE_RATE, SWAP_GAIN_HIT_RATE, SWAP_NEGATIVE_HIT_RATE,
                            SWAP_RECORD_SPAN)
    base = f"{SWAP_BASE_RATE:.0%} of league swaps came out ahead"
    v = result.verdict
    if "gain" in v.lower():
        return (f"  On swaps from {SWAP_RECORD_SPAN} a positive reading was right "
                f"{SWAP_GAIN_HIT_RATE:.0%} of the time ({base} overall).")
    if v == "Not confirmed":
        return (f"  The numbers do not back this swap. That is weak evidence against it: "
                f"on swaps from {SWAP_RECORD_SPAN} a negative reading was right "
                f"{SWAP_NEGATIVE_HIT_RATE:.0%} of the time, and {base} whatever the tool said.")
    return f"  Too close to call. From {SWAP_RECORD_SPAN}, {base} whatever the tool said."


def _ranking_lines(result: EvalResult) -> list[str]:
    """Free agents at the same side, best first, and where player_in sits."""
    rk = result.pickup_ranking
    if not rk or not result.player_in:
        return []
    side = "hitters" if result.player_in.side == "batting" else "pitchers"
    lines = [f"Best free {side} by rest-of-season SGP (ranking pickups is what the "
             "tool does best):"]
    lines.append("  " + "   ".join(
        f"{i}. {r['player']} {r['value_sgp']:+.1f}" for i, r in enumerate(rk[:5], 1)))
    p = result.player_in
    if result.pickup_rank is not None and p.value_sgp is not None:
        if result.pickup_rank == 1:
            lines.append(f"  {p.name} ({p.value_sgp:+.1f}) rates above all of them.")
        else:
            lines.append(f"  {p.name} ({p.value_sgp:+.1f}) would rank #{result.pickup_rank} "
                         "on this list.")
    return lines


def _bid_record_lines(result: EvalResult) -> list[str]:
    ref = result.bid_reference
    if not (ref and ref.get("n")):
        return []
    lines = [
        f"Past AYRL winning bids this time of year: {ref['free_share']:.0%} of adds "
        f"won at 0; paid adds median {ref['median']:.0f}u, 1 in 4 above "
        f"{ref['p75']:.0f}u, 1 in 10 above {ref['p90']:.0f}u."]
    if ref.get("slot_n"):
        lines.append(f"  {ref['slot']} slot: median {ref['slot_median']:.0f}u, "
                     f"1 in 10 above {ref['slot_p90']:.0f}u ({ref['slot_n']} paid adds)")
    if ref.get("comps"):
        comps = ", ".join(f"{n} {u}u ({y})" for n, u, y, _m in ref["comps"][:4])
        lines.append(f"  Biggest comparable bids: {comps}")
    nf = ref.get("nfbc_pct")
    if nf is not None:
        flag = ("  Likely a big bid: NFBC prices at 10%+ went for 20+ units in AYRL "
                "most of the time." if nf >= 10 else "")
        lines.append(f"  NFBC FAAB market (last 2 weeks): {nf:.0f}% of budget; AYRL "
                     f"typically pays about 4 units more.{flag}")
    return lines


def _price_lines(result: EvalResult) -> list[str]:
    if result.max_bid is None or not result.player_in:
        return []
    from move_value import (LAMBDA_FLOOR, LARGE_BID_RETURN, SMALL_BID_MAX,
                            SMALL_BID_RETURN, SWAP_RECORD_SPAN)
    lam = max(result.sgp_per_unit or 0.0, LAMBDA_FLOOR)
    alt = result.alt_value
    alt_str = (f"{alt['player']} ({alt['value_sgp']:+.2f} SGP, free)" if alt
               else "no wire list on disk; compared with an empty slot")
    lines = [f"Best free alternative: {alt_str}",
             f"Edge over the free alternative: {result.excess_sgp:+.2f} SGP",
             (f"A unit in a small early bid buys about {lam:.2f} SGP "
              if lam >= 0.10 else
              f"A unit buys about {lam:.2f} SGP at this point in the season ")
             + f"(1 SGP ~ {1 / lam:.0f} units).",
             f"Size of bid, {SWAP_RECORD_SPAN}: bids of 1 to {SMALL_BID_MAX} units returned "
             f"{SMALL_BID_RETURN:.2f} SGP per unit, bids of {SMALL_BID_MAX + 1} or more "
             f"{LARGE_BID_RETURN:.2f}, at any point in the season."]
    planned = max(result.bid_cost or 0, result.max_bid or 0)
    if planned > SMALL_BID_MAX:
        lines.append(f"  A bid above {SMALL_BID_MAX} units is in the range that has returned "
                     "little per unit; only bids of 20 or more bought clearly better players.")
    if result.early_season:
        lines.append(f"Computed max bid: {result.max_bid} units. Treat it as a rough guide "
                     "before June: for 2026 paid adds before June 1 the edge estimate had "
                     "no relationship with what the player produced. The record of past "
                     "bids above is the better guide.")
    else:
        lines.append(f"Max bid worth making: {result.max_bid} units")
    if result.bid_cost is not None and result.ev_units is not None:
        sign = "+" if result.ev_units >= 0 else ""
        lines.append(f"Your bid: {result.bid_cost} units  ({sign}{result.ev_units:.0f} "
                     f"vs max)  [{result.ev_verdict}]")
    return lines


def _build_summary(result: EvalResult) -> list[str]:
    lines = []

    # Lead with the pickup ranking: the one thing the tool measurably does well.
    rank_lines = _ranking_lines(result)
    if rank_lines:
        lines.extend(rank_lines)
        lines.append("")

    if result.player_in:
        p = result.player_in
        lines.append(f"Player In:  {p.name}")
        _append_player_detail_lines(lines, p)
        if _value_line(p):
            lines.append(_value_line(p))

    if result.player_out:
        p = result.player_out
        lines.append(f"Player Out: {p.name}")
        if _value_line(p):
            lines.append(_value_line(p))

    lines.append("")
    side = (result.player_in or result.player_out).side
    total = result.sgp_delta.get("total_sgp_delta")
    if total is not None:
        lines.append(f"Verdict: {result.verdict}  ({total:+.2f} SGP rest of season; "
                     "about 1 SGP = 1 standings point)")
        note = _verdict_note(result)
        if note:
            lines.append(note)
    lines.append("Roto SGP delta by category:")
    lines.append(_format_sgp_line(result.sgp_delta, side))

    # Marginal standings points: context, not the headline (2026 audit).
    if result.marginal_pts is not None:
        lines.append("")
        sign = "+" if result.marginal_pts >= 0 else ""
        lines.append(
            f"Standings context: {sign}{result.marginal_pts:.1f} projected roto pts "
            "against today's projected table (moves until September; most useful "
            "near the deadline and in the last month)"
        )
        if result.marginal_cat_deltas:
            swings = "  ".join(
                f"{c.upper()} {d:+.1f}" for c, d in sorted(
                    result.marginal_cat_deltas.items(), key=lambda kv: -kv[1])
            )
            lines.append(f"  Category point swings: {swings}")
        if result.replacement_fills:
            lines.append(
                f"  Replacement fill from wire: {', '.join(result.replacement_fills)}"
            )
        if result.cat_leverage:
            cats = BATTING_CATS if side == "batting" else PITCHING_CATS
            tags = " | ".join(
                f"{c.upper()} {result.cat_leverage[c]['leverage_class']}"
                for c in cats if c in result.cat_leverage
            )
            if tags:
                lines.append(f"  Category leverage: {tags}")

    # FAAB: the record of past bids and the computed price. Before June the
    # record leads, because the edge estimate behind the price is weak then.
    record, price = _bid_record_lines(result), _price_lines(result)
    for block in ((record, price) if result.early_season else (price, record)):
        if block:
            lines.append("")
            lines.extend(block)

    bidders = [o for o in result.opponent_impacts if o.likely_to_bid]
    if bidders:
        lines.append("")
        lines.append(f"Teams that can outbid you (most units first):")
        for opp in bidders[:5]:
            unit_str = f"{opp.units_remaining} units left" if opp.units_remaining is not None else "units unknown"
            lines.append(f"  {opp.team_name}  ({unit_str})")

    if result.projection_mode == "ros":
        lines.append("")
        lines.append("  [Projection mode: ROS (Rest of Season)]")

    return lines


# ---------------------------------------------------------------------------
# Main entry points
# ---------------------------------------------------------------------------

def evaluate_move(
    player_in_name:  Optional[str] = None,
    player_out_name: Optional[str] = None,
    bid_cost:        Optional[int] = None,
    move_type:       str = "pickup",
    active_teams:    Optional[list[str]] = None,
    year:            int = current_year(),
    use_ros:         Optional[bool] = None,
    log:             bool = True,
) -> EvalResult:
    """
    Evaluate a single AYRL roster move.

    Args:
        player_in_name:  name of player being added (None for drop-only)
        player_out_name: name of player being dropped (None for add-only)
        bid_cost:        AYRL units you're bidding (for pickups)
        move_type:       'pickup', 'drop', or 'trade'
        active_teams:    list of active AYRL team names (auto-detected if None)
        year:            season year for data lookups
        use_ros:         ROS projections (True) or full-season (False);
                         None picks ROS whenever the season is under way
        log:             append the full result to the evaluation log
                         (data/league_history/move_eval_log.jsonl)

    Returns:
        EvalResult with full layered evaluation. The headline is `verdict`,
        from the blended rest-of-season SGP delta; `max_bid` prices player_in
        against the best free alternative (move_value.py).
    """
    warns: list[str] = []
    use_ros = _resolve_use_ros(use_ros, year)
    proj_mode = "ros" if use_ros else "full_season"

    # Load shared data once
    denominators   = load_or_compute_denominators()
    nfbc_df        = _load_nfbc_adp_cache()
    il_summary     = _load_il_summary(year)
    team_balances  = _load_ayrl_team_balances()

    # Load unit value table (using appropriate projection set)
    # ROS trade math uses the TRUE rest-of-season feed (Steamer ROS only),
    # not the multi-system blend. The blended "ROS" feeds (zipsdc, fangraphsdc)
    # return near-full-season lines, which inflates established everyday
    # players' volume and distorts trade value. This mirrors the fix already
    # applied to season_forecast. See projections._true_ros_batting docstring.
    batting_df  = _true_ros_batting()  if use_ros else get_blended_batting()
    pitching_df = _true_ros_pitching() if use_ros else get_blended_pitching()
    if not batting_df.empty and not pitching_df.empty:
        unit_table = compute_all_unit_values(batting_df, pitching_df, denominators, year=year)
    else:
        unit_table = pd.DataFrame()
        warns.append("Projection data missing. Import Fangraphs CSVs for accurate unit values.")

    # Evaluate player_in
    p_in = None
    if player_in_name:
        p_in = evaluate_player(
            player_in_name,
            all_unit_values=unit_table,
            nfbc_df=nfbc_df,
            il_summary=il_summary,
            denominators=denominators,
            use_ros=use_ros,
            year=year,
        )
        if p_in is None:
            warns.append(
                f"'{player_in_name}' not found in projection data. "
                "Check spelling or import updated Fangraphs CSVs."
            )

    # Evaluate player_out
    p_out = None
    if player_out_name:
        p_out = evaluate_player(
            player_out_name,
            all_unit_values=unit_table,
            nfbc_df=nfbc_df,
            il_summary=il_summary,
            denominators=denominators,
            use_ros=use_ros,
            year=year,
        )
        if p_out is None:
            warns.append(
                f"'{player_out_name}' not found in projection data. "
                "SGP delta may be inaccurate."
            )

    # SGP delta from the move value: injury-adjusted ROS projection, closer
    # role applied, blended with current pace (move_value.py).
    for _p in (p_in, p_out):
        if _p is not None:
            _attach_value(_p, use_ros, year, denominators)
            warns.extend(f"{_p.name}: {f}" for f in _p.status_flags)
    # Year-to-date stats feed the pace half of the blend. Say so when the
    # file is behind (the download failed, or nothing has refreshed it).
    ytd_age: Optional[int] = None
    if use_ros and (p_in or p_out):
        try:
            from move_value import ytd_age_days as _ytd_age
            ages = [_ytd_age(year, _p.side) for _p in (p_in, p_out) if _p is not None]
            ages = [a for a in ages if a is not None]
            ytd_age = max(ages) if ages else None
            if ytd_age is None:
                warns.append("No year-to-date stats on disk: values are projection only.")
            elif ytd_age > 2:
                warns.append(f"Year-to-date stats are {ytd_age} days behind; current pace "
                             "is measured to that date.")
        except Exception:
            pass
    sgp_delta: dict[str, float] = {}
    if p_in or p_out:
        for _p, sign in ((p_in, 1.0), (p_out, -1.0)):
            if _p is None:
                continue
            for c, v in _p.value_sgp_by_cat.items():
                sgp_delta[c] = round(sgp_delta.get(c, 0.0) + sign * v, 3)
        sgp_delta["total_sgp_delta"] = round(
            (p_in.value_sgp if p_in else 0.0) - (p_out.value_sgp if p_out else 0.0), 3)

    # Unit value and EV
    # EV = (value gained) - (value lost) - (bid cost)
    # value gained = unit value of player you're adding
    # value lost   = unit value of player you're dropping
    unit_value_in  = p_in.unit_value  if p_in  else 0.0
    unit_value_out = p_out.unit_value if p_out else 0.0

    # FAAB price: SGP above the best free alternative, divided by what a unit
    # buys at this point in the season (lambda), capped at units on hand.
    from move_value import max_bid as _max_bid, sgp_per_unit as _sgp_per_unit
    lam = _sgp_per_unit(year)
    alt_value = None
    excess_sgp = None
    mbid = None
    ev_units = None
    pickup_ranking: list[dict] = []
    pickup_rank: Optional[int] = None
    if p_in is not None and move_type == "pickup":
        pickup_ranking = _rank_free_agents(
            year, p_in.side, [player_in_name, player_out_name], use_ros, denominators)
        alt_value = pickup_ranking[0] if pickup_ranking else None
        if pickup_ranking:
            pickup_rank = 1 + sum(1 for r in pickup_ranking
                                  if r["value_sgp"] > (p_in.value_sgp or 0.0))
        alt_sgp = max(0.0, alt_value["value_sgp"]) if alt_value else 0.0
        excess_sgp = round((p_in.value_sgp or 0.0) - alt_sgp, 3)
        units_left = (team_balances.get(MY_TEAM) or {}).get("units")
        try:
            units_left = int(units_left) if units_left is not None else None
        except (TypeError, ValueError):
            units_left = None
        mbid = _max_bid(excess_sgp, lam, units_left)
        ev_units = float(mbid - (bid_cost or 0))

    # Marginal standings points: the PRIMARY verdict dimension. Scores the
    # add/drop against the projected final standings with the other 11 teams
    # held fixed, so SGP in a category where our rank is locked scores zero.
    # ev_units above stays the price dimension (was the bid worth it).
    marginal_pts: Optional[float] = None
    marginal_cats: dict[str, float] = {}
    replacement_fills: list[str] = []
    best_alt: Optional[dict] = None
    cat_leverage: dict[str, dict] = {}
    if p_in or p_out:
        try:
            import standings_points as _sp
            _mres = _sp.marginal_points(
                MY_TEAM,
                add  = [player_in_name]  if p_in  else None,
                drop = [player_out_name] if p_out else None,
                year = year,
            )
            marginal_pts      = _mres["delta_pts"]
            marginal_cats     = _mres["cat_deltas"]
            replacement_fills = _mres["fill_players"]

            # Wire-baseline counterfactual: the best free agent at the same
            # lineup slot type (side), and what a straight add of him is worth.
            if p_in and move_type == "pickup":
                try:
                    _alts = _sp.best_alternative(
                        MY_TEAM, year=year, side=p_in.side,
                        exclude=[player_in_name], top_n=1,
                    )
                    best_alt = _alts[0] if _alts else None
                except Exception:
                    pass

            # Per-category leverage classes so the UI can color deltas
            # (GAINABLE = a point is cheap here; MAXED/PUNT = SGP is dead here).
            try:
                from strategy import category_leverage
                _st  = _sp.get_forecast_standings(year)
                _lev = category_leverage(year, MY_TEAM, standings=_st)
                cat_leverage = {
                    r["cat"]: {
                        "sgp_delta":      round(float(sgp_delta.get(r["cat"], 0.0)), 2),
                        "points_delta":   marginal_cats.get(r["cat"], 0.0),
                        "leverage_class": r["klass"],
                    }
                    for r in _lev
                }
            except Exception:
                pass
        except Exception as exc:
            warns.append(
                f"Standings-points model unavailable ({exc}). "
                "Verdict falls back to EV units."
            )

    # Opponent impact
    opponent_impacts: list[OpponentImpact] = []
    bid_ref: Optional[dict] = None
    if p_in:
        if active_teams is None:
            active_teams = [t for t in team_balances if t != MY_TEAM]
        _pos = str((p_in.raw_projection or {}).get("position", "") or "")
        try:
            from move_value import bid_reference as _bid_reference
            bid_ref = _bid_reference(_pos or ("SP" if p_in.side == "pitching" else "UT"),
                                     _date.today().month, year)
            from faab_scraper import load_market_data as _load_md
            _md = _load_md(p_in.name)
            bid_ref["nfbc_pct"] = _md.nfbc_awb_pct if _md else None
        except Exception:
            bid_ref = None
        opponent_impacts = assess_opponent_impact(
            p_in, team_balances=team_balances, nfbc_df=nfbc_df,
            active_teams=active_teams, bid_ref=bid_ref,
        )

    # Closer chart freshness: the 2026 chart went stale after Jul 3 unnoticed.
    try:
        import time as _time
        from closer_monkey import DEPTH_CHART_CACHE as _DCC
        if (p_in and p_in.side == "pitching") or (p_out and p_out.side == "pitching"):
            if _DCC.exists():
                _age_d = (_time.time() - _DCC.stat().st_mtime) / 86400
                if _age_d > 7:
                    warns.append(f"Closer chart is {_age_d:.0f} days old; roles may have changed.")
    except Exception:
        pass

    # --- IL-aware move intelligence ---
    # Check if the player being dropped is on the IL (free IL swap vs $25 drop),
    # or if another roster player is on the IL and could be swapped instead.
    try:
        from roster import load_rosters
        rosters = load_rosters(year, sync_il=True)
        if rosters:
            my_team = rosters.get(MY_TEAM, [])
            il_players = [
                p for p in my_team if p.get("on_il", False)
            ]

            if p_out and player_out_name:
                # Check if the player we're dropping is on the IL
                out_norm = _normalize_input_name(player_out_name)
                out_on_il = any(
                    _normalize_input_name(p.get("player_name", "")) == out_norm
                    for p in il_players
                )
                if out_on_il:
                    warns.append(
                        f"NOTE: {player_out_name} is on the IL. "
                        f"This can be an IL swap ($5 fee) instead of a drop ($25)."
                    )

            if p_out and player_out_name and il_players:
                # Check if there are OTHER IL players the user might not know about
                out_norm = _normalize_input_name(player_out_name)
                other_il = [
                    p["player_name"] for p in il_players
                    if _normalize_input_name(p.get("player_name", "")) != out_norm
                ]
                if other_il and not any(
                    _normalize_input_name(p.get("player_name", "")) == out_norm
                    for p in il_players
                ):
                    warns.append(
                        f"IL roster note: {', '.join(other_il)} "
                        f"currently on the IL. Consider an IL swap ($5) "
                        f"instead of dropping {player_out_name} ($25)."
                    )
    except Exception:
        pass

    result = EvalResult(
        move_type        = move_type,
        player_in        = p_in,
        player_out       = p_out,
        sgp_delta        = sgp_delta,
        bid_cost         = bid_cost,
        unit_value_in    = unit_value_in,
        unit_value_out   = unit_value_out,
        ev_units         = ev_units,
        ev_verdict       = _ev_verdict(ev_units),
        opponent_impacts = opponent_impacts,
        projection_mode  = proj_mode,
        warnings         = warns,
        marginal_pts        = marginal_pts,
        marginal_cat_deltas = marginal_cats,
        standings_verdict   = _standings_verdict(marginal_pts, ev_units),
        best_alternative    = best_alt,
        replacement_fills   = replacement_fills,
        cat_leverage        = cat_leverage,
        verdict             = (_sgp_verdict(sgp_delta.get("total_sgp_delta"),
                                            swap=bool(p_in and p_out and move_type == "pickup"))
                               if sgp_delta else "N/A"),
        sgp_per_unit        = lam,
        max_bid             = mbid,
        excess_sgp          = excess_sgp,
        alt_value           = alt_value,
        bid_reference       = bid_ref,
        pickup_ranking      = pickup_ranking[:8],
        pickup_rank         = pickup_rank,
        early_season        = _early_season(year),
        ytd_age_days        = ytd_age,
    )

    result.summary_lines = _build_summary(result)

    # Log SGP decomposition for every FAAB pickup. This data feeds the
    # cross-market arbitrage model planned for the 2027 Draft Tracker:
    # comparing "price of a stat at the draft" vs "price on the FAAB wire"
    # to find category-level market inefficiencies.
    if move_type == "pickup" and p_in and bid_cost is not None:
        _log_faab_sgp(result, year)
    if log:
        log_evaluation(result, year, source="evaluator")

    return result


def get_roster_snapshot(year: int = current_year()) -> dict:
    """
    Return an up-to-date roster snapshot for Trade Winds with IL flags
    synced from the MLB Stats API.

    Automatically refreshes:
      1. Current IL list (4-hour cache from MLB API)
      2. FAAB market data (if stale)

    Returns a dict with keys:
        roster: list of player dicts (with current on_il flags)
        il_players: list of player names currently on the IL
        available: list of available FA dicts
        refreshed_at: ISO timestamp
    """
    from roster import load_rosters, load_available_players
    from datetime import datetime

    # Load rosters with IL sync (this triggers MLB API refresh if cache > 4hrs)
    rosters = load_rosters(year, sync_il=True) or {}
    my_team = rosters.get(MY_TEAM, [])
    il_players = [p["player_name"] for p in my_team if p.get("on_il", False)]

    # Load available FAs
    available = load_available_players(year) or []

    # Refresh FAAB market data if stale (> 12 hours)
    try:
        from faab_scraper import refresh_faab_market
        refresh_faab_market(force=False)
    except Exception:
        pass

    return {
        "roster": my_team,
        "il_players": il_players,
        "available": available,
        "all_rosters": rosters,
        "refreshed_at": datetime.now().isoformat(),
    }


def _log_faab_sgp(result: EvalResult, year: int) -> None:
    """
    Append one line to faab_sgp_log.jsonl with the per-category SGP
    decomposition for this FAAB pickup.

    Schema per line:
      date, player, side, bid, unit_value, total_sgp,
      sgp_hr, sgp_r, sgp_rbi, sgp_sb, sgp_avg,       (batting)
      sgp_w, sgp_k, sgp_sv, sgp_era, sgp_whip,        (pitching)
      projection_mode, year
    """
    try:
        p = result.player_in
        if p is None:
            return

        entry = {
            "date": str(_date.today()),
            "player": p.name,
            "side": p.side,
            "bid": result.bid_cost,
            "unit_value": round(p.unit_value, 1),
            "total_sgp": round(p.total_sgp, 2),
            "projection_mode": result.projection_mode,
            "year": year,
        }

        # Per-category SGP (from the player eval, not the delta)
        for cat, val in p.sgp_by_cat.items():
            entry[f"sgp_{cat}"] = round(val, 3)

        FAAB_SGP_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(FAAB_SGP_LOG, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass  # never let logging break a move evaluation


def _player_record(p: Optional[PlayerEval]) -> Optional[dict]:
    if p is None:
        return None

    def _r(v, n=3):
        return round(float(v), n) if v is not None else None

    return {
        "name": p.name, "side": p.side,
        "value_sgp": _r(p.value_sgp), "ros_sgp": _r(p.ros_sgp), "pace_sgp": _r(p.pace_sgp),
        "pace_weight": _r(p.pace_weight), "ytd_sample": _r(p.ytd_sample, 1),
        "by_cat": {k: _r(v) for k, v in (p.value_sgp_by_cat or {}).items()},
        "projected_pa": p.projected_pa, "projected_ip": _r(p.projected_ip, 1),
        "adjusted_pa": p.adjusted_pa, "adjusted_ip": _r(p.adjusted_ip, 1),
        "closer_role": p.closer_role or None, "closer_committee": bool(p.closer_committee),
        "injury_risk": _r(p.injury_risk_score, 2), "il_stints": p.il_stints,
        "flags": list(p.status_flags),
    }


def evaluation_record(result: EvalResult, year: int, source: str = "evaluator",
                      **extra) -> dict:
    """Everything needed to re-score an evaluation after the season.

    `source` says who asked: "evaluator" for a move run in the dashboard,
    "weekly" for a league transaction scored by weekly_capture.py. `extra`
    carries the transaction's own facts (team, date, units paid).
    """
    from datetime import datetime as _dt
    rec = {
        "logged_at": _dt.now().isoformat(timespec="seconds"),
        "year": year, "source": source,
        "move_type": result.move_type, "projection_mode": result.projection_mode,
        "in": _player_record(result.player_in),
        "out": _player_record(result.player_out),
        "sgp_delta": result.sgp_delta.get("total_sgp_delta") if result.sgp_delta else None,
        "verdict": result.verdict,
        "bid": result.bid_cost,
        "sgp_per_unit": result.sgp_per_unit,
        "max_bid": result.max_bid,
        "excess_sgp": result.excess_sgp,
        "best_free": result.alt_value,
        "pickup_rank": result.pickup_rank,
        "pickup_ranking": result.pickup_ranking[:5],
        "marginal_pts": result.marginal_pts,
        "early_season": result.early_season,
        "ytd_age_days": result.ytd_age_days,
        "warnings": list(result.warnings),
    }
    rec.update(extra)
    return rec


def log_evaluation(result: EvalResult, year: int, source: str = "evaluator",
                   path: Optional[Path] = None, **extra) -> Optional[dict]:
    """Append one evaluation_record line to the evaluation log.

    Returns the record written, or None when writing failed. Logging never
    breaks an evaluation.
    """
    try:
        rec = evaluation_record(result, year, source, **extra)
        out = Path(path) if path else EVAL_LOG
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        return rec
    except Exception:
        return None


# ---------------------------------------------------------------------------
# League-wide scoring (weekly_capture.py)
# ---------------------------------------------------------------------------

def league_move_context(year: int, use_ros: Optional[bool] = None) -> dict:
    """Load once what score_league_move needs for a batch of moves."""
    use_ros = _resolve_use_ros(use_ros, year)
    denominators = load_or_compute_denominators()
    batting_df  = _true_ros_batting()  if use_ros else get_blended_batting()
    pitching_df = _true_ros_pitching() if use_ros else get_blended_pitching()
    if not batting_df.empty and not pitching_df.empty:
        unit_table = compute_all_unit_values(batting_df, pitching_df, denominators, year=year)
    else:
        unit_table = pd.DataFrame()
    return {
        "year": year, "use_ros": use_ros, "denominators": denominators,
        "nfbc_df": _load_nfbc_adp_cache(), "il_summary": _load_il_summary(year),
        "unit_table": unit_table,
        "ranking": {},          # side -> ranked free agents, filled on first use
    }


def score_league_move(
    player_in_name:  Optional[str] = None,
    player_out_name: Optional[str] = None,
    units_paid:      Optional[int] = None,
    tx_date:         Optional[_date] = None,
    context:         Optional[dict] = None,
    year:            Optional[int] = None,
) -> EvalResult:
    """
    Value any team's add, drop or swap the way evaluate_move values yours.

    Same player values, verdict, free-agent ranking and unit price. Left out
    are the parts tied to Trade Winds: marginal standings points, your units
    on hand (the max bid is not capped), your IL slots and the bidder list.
    Values are as of today's projection and year-to-date files; the unit
    price is taken at `tx_date`.

    A player missing from the projections comes back as None on the result,
    with a warning, so the caller can still log the move.
    """
    ctx = context or league_move_context(year or current_year())
    year = ctx["year"]
    use_ros, den = ctx["use_ros"], ctx["denominators"]
    warns: list[str] = []

    def _player(name: Optional[str]) -> Optional[PlayerEval]:
        if not name:
            return None
        pe = evaluate_player(name, all_unit_values=ctx["unit_table"], nfbc_df=ctx["nfbc_df"],
                             il_summary=ctx["il_summary"], denominators=den,
                             use_ros=use_ros, year=year)
        if pe is None:
            warns.append(f"'{name}' not found in projection data.")
            return None
        _attach_value(pe, use_ros, year, den)
        warns.extend(f"{pe.name}: {f}" for f in pe.status_flags)
        return pe

    p_in, p_out = _player(player_in_name), _player(player_out_name)

    sgp_delta: dict[str, float] = {}
    for _p, sign in ((p_in, 1.0), (p_out, -1.0)):
        if _p is None:
            continue
        for c, v in _p.value_sgp_by_cat.items():
            sgp_delta[c] = round(sgp_delta.get(c, 0.0) + sign * v, 3)
    if p_in or p_out:
        sgp_delta["total_sgp_delta"] = round(
            (p_in.value_sgp if p_in else 0.0) - (p_out.value_sgp if p_out else 0.0), 3)

    from move_value import max_bid as _max_bid, sgp_per_unit as _sgp_per_unit
    from move_value import early_season as _early, ytd_age_days as _ytd_age
    lam = _sgp_per_unit(year, tx_date)
    ranking: list[dict] = []
    rank = alt = excess = mbid = ev_units = None
    if p_in is not None:
        if p_in.side not in ctx["ranking"]:
            ctx["ranking"][p_in.side] = _rank_free_agents(year, p_in.side, [], use_ros, den)
        me = _normalize_input_name(p_in.name)
        ranking = [r for r in ctx["ranking"][p_in.side]
                   if _normalize_input_name(r["player"]) != me]
        if ranking:
            alt = ranking[0]
            rank = 1 + sum(1 for r in ranking if r["value_sgp"] > (p_in.value_sgp or 0.0))
        alt_sgp = max(0.0, alt["value_sgp"]) if alt else 0.0
        excess = round((p_in.value_sgp or 0.0) - alt_sgp, 3)
        mbid = _max_bid(excess, lam, None)
        if units_paid is not None:
            ev_units = float(mbid - units_paid)

    ages = [a for a in (_ytd_age(year, q.side) for q in (p_in, p_out) if q is not None)
            if a is not None] if use_ros else []
    is_swap = bool(p_in and p_out)
    result = EvalResult(
        move_type        = "pickup" if (p_in or player_in_name) else "drop",
        player_in        = p_in,
        player_out       = p_out,
        sgp_delta        = sgp_delta,
        bid_cost         = units_paid,
        unit_value_in    = p_in.unit_value if p_in else 0.0,
        unit_value_out   = p_out.unit_value if p_out else 0.0,
        ev_units         = ev_units,
        ev_verdict       = _ev_verdict(ev_units),
        projection_mode  = "ros" if use_ros else "full_season",
        warnings         = warns,
        verdict          = (_sgp_verdict(sgp_delta.get("total_sgp_delta"), swap=is_swap)
                            if sgp_delta else "N/A"),
        sgp_per_unit     = lam,
        max_bid          = mbid,
        excess_sgp       = excess,
        alt_value        = alt,
        pickup_ranking   = ranking[:8],
        pickup_rank      = rank,
        early_season     = bool(_early(year, tx_date)),
        ytd_age_days     = max(ages) if ages else None,
    )
    return result


def trade_what_if(year: int, your_players_out: list[str],
                  their_players_in: list[str], other_team: str,
                  team: str = MY_TEAM) -> dict:
    """Re-run the season forecast with both rosters changed.

    Returns {"before", "after", "delta_points", "partner_delta_points",
    "delta_p_first"} for `team` (and the partner's point change).
    """
    from forecast_scenario import apply_roster_change, _odds, _team_row
    from season_forecast import load_fantasy_rosters, run_season_forecast
    base = load_fantasy_rosters(year)
    if not base:
        raise RuntimeError("no roster file")
    after, ch1 = apply_roster_change(base, team, their_players_in, your_players_out)
    after, ch2 = apply_roster_change(after, other_team, your_players_out, their_players_in)
    missing = ch1["drop_not_found"] + ch2["drop_not_found"]
    if missing:
        raise RuntimeError(f"players not on the expected rosters: {', '.join(missing)}")
    b_df, b_meta = run_season_forecast(year, rosters_override=base)
    a_df, a_meta = run_season_forecast(year, rosters_override=after)

    def pts(df, t):
        r = _team_row(df, t)
        return r.get("total_points")

    def d(a, b):
        return round(a - b, 2) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None

    b_odds, a_odds = _odds(b_meta, team), _odds(a_meta, team)
    return {
        "before": {"points": pts(b_df, team), **b_odds},
        "after": {"points": pts(a_df, team), **a_odds},
        "delta_points": d(pts(a_df, team), pts(b_df, team)),
        "partner_delta_points": d(pts(a_df, other_team), pts(b_df, other_team)),
        "delta_p_first": d(a_odds.get("p_first"), b_odds.get("p_first")),
    }


def evaluate_trade(
    your_players_out: list[str],
    their_players_in:  list[str],
    year: int = current_year(),
    use_ros: Optional[bool] = None,
    other_team: Optional[str] = None,
    run_forecast: bool = True,
) -> dict:
    """
    Evaluate a trade: compare the SGP/unit value of players going out vs. coming in.

    Headline: when `other_team` is given, in season, and run_forecast is on,
    the league forecast is re-run with both rosters changed and the verdict
    reads from Trade Winds' projected points before vs after (the method the
    2026 deadline brief relied on). Otherwise it reads from the blended
    rest-of-season SGP delta. Marginal points ride along as context.

    Returns a dict with:
      - your_side:  list of PlayerEval for players you send
      - their_side: list of PlayerEval for players you receive
      - your_total_sgp:  total SGP you're giving up
      - their_total_sgp: total SGP you're receiving
      - sgp_delta:       net SGP change for your team (positive = win the trade)
      - your_unit_value:  total unit value you send
      - their_unit_value: total unit value you receive
      - unit_value_delta: net unit value change
      - verdict: "Win", "Loss", "Fair"
    """
    use_ros      = _resolve_use_ros(use_ros, year)
    proj_mode    = "ros" if use_ros else "full_season"
    denominators = load_or_compute_denominators()
    nfbc_df      = _load_nfbc_adp_cache()
    il_summary   = _load_il_summary(year)

    # ROS trade math uses the TRUE rest-of-season feed (Steamer ROS only),
    # not the multi-system blend. The blended "ROS" feeds (zipsdc, fangraphsdc)
    # return near-full-season lines, which inflates established everyday
    # players' volume and distorts trade value. This mirrors the fix already
    # applied to season_forecast. See projections._true_ros_batting docstring.
    batting_df  = _true_ros_batting()  if use_ros else get_blended_batting()
    pitching_df = _true_ros_pitching() if use_ros else get_blended_pitching()
    unit_table  = (
        compute_all_unit_values(batting_df, pitching_df, denominators, year=year)
        if not batting_df.empty and not pitching_df.empty
        else pd.DataFrame()
    )

    your_evals  = []
    their_evals = []
    warns       = []

    for name in your_players_out:
        p = evaluate_player(name, unit_table, nfbc_df, None, il_summary, denominators, use_ros=use_ros, year=year)
        if p:
            your_evals.append(p)
        else:
            warns.append(f"'{name}' not found in projections.")

    for name in their_players_in:
        p = evaluate_player(name, unit_table, nfbc_df, None, il_summary, denominators, use_ros=use_ros, year=year)
        if p:
            their_evals.append(p)
        else:
            warns.append(f"'{name}' not found in projections.")

    for _p in your_evals + their_evals:
        _attach_value(_p, use_ros, year, denominators)
        warns.extend(f"{_p.name}: {f}" for f in _p.status_flags)
    your_sgp   = sum((p.value_sgp or 0.0) for p in your_evals)
    their_sgp  = sum((p.value_sgp or 0.0) for p in their_evals)
    your_val   = sum(p.unit_value for p in your_evals)
    their_val  = sum(p.unit_value for p in their_evals)
    delta_sgp  = round(their_sgp - your_sgp, 3)
    delta_val  = round(their_val - your_val, 1)

    # Marginal standings points for BOTH sides (standings_points.py), with
    # replacement fill for net-opened roster slots so a 2-for-1 is scored
    # with the wire player who really fills the hole. The verdict reads from
    # MY side's marginal points; the partner's delta is reported alongside
    # (useful for pitching the trade). Raw SGP sums stay in the result for
    # display and as the fallback verdict basis when roster/forecast data
    # is unavailable.
    my_marginal:      Optional[float] = None
    partner_marginal: Optional[float] = None
    my_marginal_cats:      dict[str, float] = {}
    partner_marginal_cats: dict[str, float] = {}
    my_fills:      list[str] = []
    partner_fills: list[str] = []
    cat_leverage:  dict[str, dict] = {}
    verdict_basis = "sgp"
    try:
        import standings_points as _sp
        _mres = _sp.marginal_points(
            MY_TEAM, add=their_players_in, drop=your_players_out, year=year,
        )
        my_marginal      = _mres["delta_pts"]
        my_marginal_cats = _mres["cat_deltas"]
        my_fills         = _mres["fill_players"]
        verdict_basis    = "marginal_points"

        if other_team:
            try:
                _pres = _sp.marginal_points(
                    other_team, add=your_players_out, drop=their_players_in,
                    year=year,
                )
                partner_marginal      = _pres["delta_pts"]
                partner_marginal_cats = _pres["cat_deltas"]
                partner_fills         = _pres["fill_players"]
            except Exception:
                pass

        try:
            from strategy import category_leverage
            _st  = _sp.get_forecast_standings(year)
            _lev = category_leverage(year, MY_TEAM, standings=_st)
            _sgp_by_cat: dict[str, float] = {}
            for p in their_evals:
                for c, v in p.sgp_by_cat.items():
                    _sgp_by_cat[c] = _sgp_by_cat.get(c, 0.0) + v
            for p in your_evals:
                for c, v in p.sgp_by_cat.items():
                    _sgp_by_cat[c] = _sgp_by_cat.get(c, 0.0) - v
            cat_leverage = {
                r["cat"]: {
                    "sgp_delta":      round(_sgp_by_cat.get(r["cat"], 0.0), 2),
                    "points_delta":   my_marginal_cats.get(r["cat"], 0.0),
                    "leverage_class": r["klass"],
                }
                for r in _lev
            }
        except Exception:
            pass
    except Exception as exc:
        warns.append(
            f"Standings-points model unavailable ({exc}). "
            "Verdict falls back to raw SGP."
        )

    # Verdict: blended rest-of-season SGP (2026 audit: marginal points were
    # no better than raw SGP in hindsight). A full league what-if, when it
    # runs, takes over the headline below.
    verdict = f"{_sgp_verdict(delta_sgp)} ({delta_sgp:+.1f} SGP rest of season)"
    verdict_basis = "sgp"

    what_if = None
    if run_forecast and other_team and use_ros:
        try:
            what_if = trade_what_if(year, your_players_out, their_players_in, other_team)
            d = what_if.get("delta_points")
            if isinstance(d, (int, float)):
                verdict_basis = "forecast_what_if"
                tag = ("Win" if d >= 1.0 else "Loss" if d <= -1.0 else "Neutral")
                verdict = (f"{tag} ({d:+.1f} projected standings pts from a full league "
                           f"re-run; {delta_sgp:+.1f} SGP)")
        except Exception as exc:
            warns.append(f"League what-if unavailable ({exc}); verdict from SGP.")

    return {
        "your_side":               your_evals,
        "their_side":              their_evals,
        "your_total_sgp":          round(your_sgp, 3),
        "their_total_sgp":         round(their_sgp, 3),
        "sgp_delta":               delta_sgp,
        "your_unit_value":         your_val,
        "their_unit_value":        their_val,
        "unit_value_delta":        delta_val,
        "verdict":                 verdict,
        "verdict_basis":           verdict_basis,
        "what_if":                 what_if,
        "my_marginal_pts":         my_marginal,
        "my_marginal_cats":        my_marginal_cats,
        "my_replacement_fills":    my_fills,
        "partner_marginal_pts":    partner_marginal,
        "partner_marginal_cats":   partner_marginal_cats,
        "partner_replacement_fills": partner_fills,
        "cat_leverage":            cat_leverage,
        "warnings":                warns,
        "other_team":              other_team,
        "projection_mode":         proj_mode,
    }


def print_result(result: EvalResult) -> None:
    """Pretty-print an EvalResult to stdout."""
    print()
    print("=" * 60)
    print(f"  MOVE EVALUATION: {result.move_type.upper()}")
    print("=" * 60)
    for line in result.summary_lines:
        print(line)
    if result.warnings:
        print()
        for w in result.warnings:
            print(f"  [!] {w}")
    print()


def print_trade_result(trade: dict) -> None:
    """Pretty-print a trade evaluation result to stdout."""
    print()
    print("=" * 60)
    print("  TRADE EVALUATION")
    print("=" * 60)

    print("\nYou send:")
    for p in trade["your_side"]:
        print(f"  {p.name:25s}  SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
    print(f"  {'TOTAL':25s}  SGP: {trade['your_total_sgp']:+.2f}  Value: {trade['your_unit_value']:.1f} units")

    print("\nYou receive:")
    for p in trade["their_side"]:
        print(f"  {p.name:25s}  SGP: {p.total_sgp:+.2f}  Value: {p.unit_value:.1f} units")
    print(f"  {'TOTAL':25s}  SGP: {trade['their_total_sgp']:+.2f}  Value: {trade['their_unit_value']:.1f} units")

    print()
    sign = "+" if trade["sgp_delta"] >= 0 else ""
    print(f"  Net SGP delta:   {sign}{trade['sgp_delta']:.2f} pts")
    sign = "+" if trade["unit_value_delta"] >= 0 else ""
    print(f"  Net unit delta:  {sign}{trade['unit_value_delta']:.1f} units")

    mm = trade.get("my_marginal_pts")
    if mm is not None:
        print(f"  Standings impact (you):     {mm:+.1f} projected roto pts")
        if trade.get("my_marginal_cats"):
            swings = "  ".join(f"{c.upper()} {d:+.1f}"
                               for c, d in trade["my_marginal_cats"].items())
            print(f"    Category point swings: {swings}")
        if trade.get("my_replacement_fills"):
            print(f"    Replacement fill from wire: {', '.join(trade['my_replacement_fills'])}")
    pm = trade.get("partner_marginal_pts")
    if pm is not None and trade.get("other_team"):
        print(f"  Standings impact ({trade['other_team']}): {pm:+.1f} projected roto pts")

    print(f"  Verdict:         {trade['verdict']}")

    if trade.get("projection_mode") == "ros":
        print()
        print("  [Projection mode: ROS (Rest of Season)]")

    if trade["warnings"]:
        print()
        for w in trade["warnings"]:
            print(f"  [!] {w}")
    print()


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    args = sys.argv[1:]

    if "--trade" in args:
        # Usage: python evaluator.py --trade "Player A,Player B" "Player C,Player D"
        idx = args.index("--trade")
        if len(args) > idx + 2:
            out_names = [n.strip() for n in args[idx + 1].split(",")]
            in_names  = [n.strip() for n in args[idx + 2].split(",")]
            result = evaluate_trade(out_names, in_names)
            print_trade_result(result)
        else:
            print('Usage: python evaluator.py --trade "Out Player1,Out Player2" "In Player1,In Player2"')

    elif len(args) >= 1:
        # Usage: python evaluator.py "Player In" ["Player Out"] [bid_units]
        player_in  = args[0]
        player_out = args[1] if len(args) > 1 else None
        bid        = int(args[2]) if len(args) > 2 else None
        result     = evaluate_move(player_in, player_out, bid)
        print_result(result)

    else:
        print("Trade Winds Move Evaluator\n")
        print("Usage:")
        print('  python evaluator.py "Corbin Carroll" "Tyler O\'Neill" 18')
        print('  python evaluator.py --trade "Player A,Player B" "Player C,Player D"')
