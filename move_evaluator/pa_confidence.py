"""
pa_confidence.py — Playing time confidence scoring for Trade Winds Move Evaluator.

Phase 2 enhancement: estimates how reliable a player's projected PA/IP is,
using signals from multiple sources:

  For hitters:
    - Fangraphs Depth Charts PA (primary playing time signal)
    - Average batting order position (leadoff-3 = everyday; 7-9 = platoon/bench risk)
    - Injury risk score (high risk = discount projected PA)
    - Position scarcity (catchers get fewer PA on average)
    - Delta between blended PA and Depth Charts PA (large gap = uncertainty)

  For pitchers:
    - Depth Charts IP vs. blended projection IP gap
    - Starter vs. Reliever (SPs have more stable IP; RPs volatile)
    - Injury risk score (high risk = IP discount)
    - GS/G ratio (confirms starter role)
    - Historical IP% of projected (using prior season data if available)

Output is a PAConfidence dataclass with:
  - confidence_tier: "High" | "Moderate" | "Low" | "Speculative"
  - adjusted_pa: PA after injury-risk discount (hitters)
  - adjusted_ip: IP after injury-risk discount (pitchers)
  - confidence_score: float 0-100
  - factors: list of human-readable strings explaining the rating

The adjusted PA/IP feeds into the SGP delta calculation.

The injury discount is RESIDUAL (July 2026 fix): projections already embed
league-average durability, so only the excess IL-event probability beyond
the league baseline reduces expected volume, capped at ~10%. See
residual_injury_discount() for the formula and rationale.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


# ---------------------------------------------------------------------------
# Data class
# ---------------------------------------------------------------------------

@dataclass
class PAConfidence:
    """Result of playing time confidence assessment."""
    side:              str    # "batting" or "pitching"
    raw_pa:            Optional[int]   = None
    raw_ip:            Optional[float] = None
    adjusted_pa:       Optional[int]   = None
    adjusted_ip:       Optional[float] = None
    confidence_score:  float           = 50.0   # 0-100
    confidence_tier:   str             = "Moderate"
    factors:           list[str]       = field(default_factory=list)

    @property
    def as_dict(self) -> dict:
        return {
            "side":             self.side,
            "raw_pa":           self.raw_pa,
            "raw_ip":           self.raw_ip,
            "adjusted_pa":      self.adjusted_pa,
            "adjusted_ip":      self.adjusted_ip,
            "confidence_score": self.confidence_score,
            "confidence_tier":  self.confidence_tier,
            "factors":          self.factors,
        }


# ---------------------------------------------------------------------------
# Confidence scoring constants
# ---------------------------------------------------------------------------

# Batting order risk: how much the PA projection should be discounted
# based on average lineup slot (lower slot = more uncertain PA)
_BAT_ORDER_PA_DISCOUNT: dict[int, float] = {
    1: 1.00,  # leadoff: everyday, full PA
    2: 1.00,
    3: 0.98,  # cleanup: occasionally sits vs. tough LHP
    4: 0.97,
    5: 0.95,
    6: 0.90,  # lower-half: platooning risk
    7: 0.85,
    8: 0.80,  # near bench
    9: 0.75,  # pitcher slot or back-end catcher
}

# ---------------------------------------------------------------------------
# Injury volume discount — RESIDUAL model (July 2026 double-discount fix)
# ---------------------------------------------------------------------------
#
# ATC/Steamer/ZiPS playing-time projections already embed league-average
# durability: a fragile player projects 480 PA rather than 620 partly
# because expected missed time is priced in. The old flat risk-score
# discount (up to 35%) shaved projected volume a SECOND time, so a
# two-stint veteran was penalized twice. The residual model discounts only
# the risk BEYOND the league-average expectation that projections already
# carry:
#
#   expected_excess_miss = max(0, p_event - p_baseline) * E[missed_frac | event]
#   discount             = min(cap, expected_excess_miss)
#
# where p_event comes from injury_model.il_probability() (real 2021-2026
# IL outcomes) and p_baseline is the league-average IL-event probability
# for the same window (IL panel base rate ~0.43 per full season, rescaled
# with the same constant-hazard identity p_w = 1 - (1 - p) ** w that
# il_probability uses). A clean-history player sits at or below baseline
# and gets ~zero discount; a two-stint pitcher gets a small single-digit
# haircut instead of up to 35%.

# League-average P(IL event) over a FULL season. Fallback when the IL
# panel artifact is unavailable; matches the July 2026 panel base rate.
_LEAGUE_BASE_P_SEASON = 0.43

# Cap on the residual volume discount (modest by design: the projections
# carry most of the durability signal; this only prices the excess).
_INJURY_DISCOUNT_CAP = 0.10

_base_rate_cache: list = []   # memoized [float] once looked up


def _league_base_p_season() -> float:
    """IL panel base rate if the artifact is readable, else the constant."""
    if not _base_rate_cache:
        rate = _LEAGUE_BASE_P_SEASON
        try:
            import il_panel
            artifact = il_panel.load_artifact() or {}
            rate = float(artifact.get("base_rate") or _LEAGUE_BASE_P_SEASON)
        except Exception:
            pass
        _base_rate_cache.append(rate)
    return _base_rate_cache[0]


def residual_injury_discount(
    p_event:           Optional[float],
    missed_frac_mean:  Optional[float],
    window_fraction:   float           = 1.0,
    p_baseline_season: Optional[float] = None,
    cap:               float           = _INJURY_DISCOUNT_CAP,
) -> float:
    """
    Return a [1 - cap, 1.0] multiplier for projected PA/IP.

    Args:
        p_event:           P(IL event over the window) for THIS player,
                           e.g. il_probability(...)["p_event_ros"].
        missed_frac_mean:  E[fraction of the window missed | IL event],
                           e.g. il_probability(...)["missed_frac_dist"]["mean"].
        window_fraction:   remaining share of the season the projection
                           covers (must match the window p_event was
                           computed for).
        p_baseline_season: league-average full-season event probability.
                           None -> IL panel base rate (fallback 0.43).
        cap:               maximum volume discount.

    Only the excess probability above the window-scaled baseline reduces
    expected playing time (see module comment above). Missing inputs
    return 1.0 (no discount) — never guess a haircut.
    """
    if p_event is None or missed_frac_mean is None:
        return 1.0
    base = p_baseline_season if p_baseline_season is not None else _league_base_p_season()
    w = max(0.0, min(1.0, float(window_fraction)))
    p_base_window = 1.0 - (1.0 - float(base)) ** w
    excess = max(0.0, float(p_event) - p_base_window)
    return 1.0 - min(float(cap), excess * float(missed_frac_mean))


def _injury_discount_fallback(risk_score: float, cap: float = _INJURY_DISCOUNT_CAP) -> float:
    """
    Residual-style discount when the caller has no il_probability() output,
    only the 0-10 GBM risk score. A score of ~4 is treated as the
    league-average risk that projections already price; only the excess
    above it discounts volume, at 1.5%/point, capped. Risk 10 -> ~9%,
    risk 6 -> 3%, risk <= 4 -> 0%.
    """
    return 1.0 - min(float(cap), max(0.0, float(risk_score) - 4.0) * 0.015)


# ---------------------------------------------------------------------------
# Hitter PA confidence
# ---------------------------------------------------------------------------

def assess_batter_confidence(
    projected_pa:     Optional[int],
    depth_charts_pa:  Optional[int]   = None,
    avg_bat_order:    Optional[float] = None,
    injury_risk_score: float          = 3.0,
    position:         Optional[str]   = None,
    season_fraction_remaining: float  = 1.0,
    il_prob:          Optional[dict]  = None,
) -> PAConfidence:
    """
    Assess playing time confidence for a hitter.

    Args:
        projected_pa:     Depth Charts-adjusted PA from blended projections
        depth_charts_pa:  Raw Depth Charts PA (if different from projected_pa)
        avg_bat_order:    Historical average batting order slot (1-9)
        injury_risk_score: Phase 2 model output (0-10)
        position:         Position string for context
        season_fraction_remaining: fraction of the MLB season left (1.0 = full
                          season). Scales the absolute PA tier thresholds so
                          ROS projections (e.g. 280 PA in July) tier the same
                          as the equivalent full-season pace.
        il_prob:          Optional injury_model.il_probability() dict for this
                          player (keys "p_event_ros", "missed_frac_dist"). When
                          provided, the injury volume discount is the RESIDUAL
                          excess-risk discount (see residual_injury_discount);
                          when absent, a risk-score fallback with the same cap
                          is used.

    Returns:
        PAConfidence for a batter.
    """
    factors: list[str] = []
    score   = 50.0  # baseline: moderate
    frac    = max(0.05, min(1.0, season_fraction_remaining))

    # No PA projection available
    if projected_pa is None or projected_pa <= 0:
        return PAConfidence(
            side="batting",
            raw_pa=projected_pa,
            adjusted_pa=None,
            confidence_score=20.0,
            confidence_tier="Speculative",
            factors=["No PA projection available"],
        )

    adjusted_pa = float(projected_pa)

    # 1. Absolute PA level (higher PA = more certainty they're an everyday player)
    # Thresholds are full-season volumes, scaled by season_fraction_remaining so
    # ROS projections are judged against the pace remaining, not a full year.
    if projected_pa >= 550 * frac:
        score += 20.0
        factors.append(f"Everyday player (proj. {projected_pa} PA)")
    elif projected_pa >= 450 * frac:
        score += 10.0
        factors.append(f"Regular starter (proj. {projected_pa} PA)")
    elif projected_pa >= 350 * frac:
        score += 0.0
        factors.append(f"Part-time role (proj. {projected_pa} PA)")
    else:
        score -= 15.0
        factors.append(f"Bench/platoon risk (proj. {projected_pa} PA)")

    # 2. Depth Charts vs. blended PA gap
    if depth_charts_pa is not None and depth_charts_pa > 0:
        ratio = depth_charts_pa / max(projected_pa, 1)
        if ratio < 0.80:
            score -= 10.0
            factors.append(
                f"DC PA ({depth_charts_pa}) well below blend ({projected_pa}): "
                "playing time uncertain"
            )
        elif ratio > 1.20:
            score -= 5.0
            factors.append(
                f"DC PA ({depth_charts_pa}) exceeds blend ({projected_pa}): "
                "projection systems conservative"
            )

    # 3. Batting order position
    # Apply a PA discount only for meaningful slot extremes (leadoff-3 or 7-9).
    # Middle slots (4-6) do not warrant a PA haircut — cleanup hitters are still
    # everyday players even if not at full 650+ PA. Applying the discount table
    # unconditionally was incorrectly penalizing slots 4-6 by 3-5%.
    if avg_bat_order is not None:
        slot = int(round(avg_bat_order))
        if slot <= 3:
            score += 10.0
            factors.append(f"Hits high in order (avg slot {avg_bat_order:.1f})")
        elif slot >= 7:
            bo_discount = _BAT_ORDER_PA_DISCOUNT.get(slot, 0.85)
            adjusted_pa *= bo_discount
            score -= 10.0
            factors.append(f"Low lineup slot (avg {avg_bat_order:.1f}): platoon/bench risk")

    # 4. Injury risk: residual volume discount (excess over league-average
    # durability only; projections already price the average — see
    # residual_injury_discount).
    if il_prob and il_prob.get("p_event_ros") is not None:
        inj_discount = residual_injury_discount(
            p_event          = il_prob.get("p_event_ros"),
            missed_frac_mean = (il_prob.get("missed_frac_dist") or {}).get("mean"),
            window_fraction  = frac,
        )
    else:
        inj_discount = _injury_discount_fallback(injury_risk_score)
    if inj_discount < 1.0:
        pct_lost = round((1.0 - inj_discount) * 100, 1)
        factors.append(
            f"Injury risk ({injury_risk_score:.1f}/10): ~{pct_lost}% excess-risk "
            "PA discount (average durability already in projections)"
        )
        score -= (1.0 - inj_discount) * 60  # scale to score points
    elif injury_risk_score >= 6.5:
        # Elevated risk with no excess volume haircut is still information:
        # keep the warning visible without double-counting the stats.
        factors.append(
            f"Injury risk ({injury_risk_score:.1f}/10) elevated; projections "
            "already price average durability"
        )
    if injury_risk_score >= 6.5:
        score -= 6.0
    adjusted_pa *= inj_discount

    # 5. Catcher PA note
    # Catchers play fewer games than other positions due to rest days (back-to-back
    # catching is rare), regardless of where they hit in the order. This is
    # independent of the batting order discount: a catcher batting 2nd still
    # accumulates fewer PA than a 2B batting 2nd. Apply unconditionally.
    pos = str(position or "").strip().upper()
    if pos == "C":
        adjusted_pa *= 0.93  # catchers rest more (~93% of projected PA)
        score -= 5.0
        factors.append("Catchers typically play ~93% of projected PA (rest day pattern)")

    # Clamp and tier
    score = max(0.0, min(100.0, score))
    tier  = _score_to_tier(score)

    return PAConfidence(
        side             = "batting",
        raw_pa           = projected_pa,
        adjusted_pa      = max(0, round(adjusted_pa)),
        confidence_score = round(score, 1),
        confidence_tier  = tier,
        factors          = factors,
    )


# ---------------------------------------------------------------------------
# Pitcher IP confidence
# ---------------------------------------------------------------------------

def assess_pitcher_confidence(
    projected_ip:     Optional[float],
    depth_charts_ip:  Optional[float] = None,
    gs:               Optional[int]   = None,    # projected starts
    g:                Optional[int]   = None,    # projected appearances
    injury_risk_score: float          = 4.0,
    position:         Optional[str]   = None,
    season_fraction_remaining: float  = 1.0,
    il_prob:          Optional[dict]  = None,
) -> PAConfidence:
    """
    Assess playing time confidence for a pitcher.

    Args:
        projected_ip:     IP-adjusted blended projection
        depth_charts_ip:  Raw Depth Charts IP (if available)
        gs:               Projected games started
        g:                Projected games appeared
        injury_risk_score: Phase 2 model output (0-10)
        position:         "SP", "RP", "CL", etc.
        season_fraction_remaining: fraction of the MLB season left (1.0 = full
                          season). Scales the absolute IP tier thresholds so
                          ROS projections (e.g. 90 IP in July) tier the same
                          as the equivalent full-season pace.
        il_prob:          Optional injury_model.il_probability() dict for this
                          player (keys "p_event_ros", "missed_frac_dist"). When
                          provided, the injury volume discount is the RESIDUAL
                          excess-risk discount (see residual_injury_discount);
                          when absent, a risk-score fallback with the same cap
                          is used.

    Returns:
        PAConfidence for a pitcher.
    """
    factors: list[str] = []
    score   = 50.0
    frac    = max(0.05, min(1.0, season_fraction_remaining))

    if projected_ip is None or projected_ip <= 0:
        return PAConfidence(
            side="pitching",
            raw_ip=projected_ip,
            adjusted_ip=None,
            confidence_score=20.0,
            confidence_tier="Speculative",
            factors=["No IP projection available"],
        )

    adjusted_ip = float(projected_ip)
    pos = str(position or "").strip().upper()

    # Infer role.
    # Closers (CL) are high-leverage relievers with confirmed saves roles;
    # they warrant less volatility penalty than a generic middle reliever.
    is_closer = pos in ("CL", "CLOSER")
    is_sp = pos in ("SP", "P") or (
        gs is not None and g is not None and g > 0 and gs / g >= 0.6
    )
    is_rp = not is_sp   # includes closers

    # 1. IP level
    # Thresholds are full-season volumes, scaled by season_fraction_remaining so
    # ROS projections are judged against the pace remaining, not a full year.
    if is_sp:
        if projected_ip >= 180 * frac:
            score += 20.0
            label = "Full-season SP workload" if frac >= 1.0 else "Full SP workload"
            factors.append(f"{label} ({projected_ip:.0f} IP)")
        elif projected_ip >= 140 * frac:
            score += 10.0
            factors.append(f"Mid-rotation SP load ({projected_ip:.0f} IP)")
        elif projected_ip >= 80 * frac:
            score -= 5.0
            factors.append(f"Limited SP role ({projected_ip:.0f} IP): injury or rotation risk")
        else:
            score -= 20.0
            factors.append(f"Swing-man/spot start role ({projected_ip:.0f} IP)")
    else:
        # Reliever
        if projected_ip >= 65 * frac:
            score += 10.0
            factors.append(f"High-leverage RP ({projected_ip:.0f} IP)")
        elif projected_ip >= 45 * frac:
            score += 0.0
            factors.append(f"Middle RP ({projected_ip:.0f} IP)")
        else:
            score -= 15.0
            factors.append(f"Fringe RP ({projected_ip:.0f} IP): roster spot uncertain")

    # 2. Role confirmation from GS/G ratio
    if gs is not None and g is not None and g > 0:
        gs_pct = gs / g
        if gs_pct >= 0.8 and is_sp:
            score += 5.0
            factors.append(f"Confirmed starter ({gs}/{g} GS/G)")
        elif gs_pct < 0.2 and is_rp:
            score += 5.0
            factors.append(f"Confirmed reliever ({gs}/{g} GS/G)")
        elif 0.2 <= gs_pct <= 0.6:
            score -= 10.0
            factors.append(f"Mixed SP/RP role ({gs}/{g} GS/G): IP volatile")

    # 3. DC IP gap
    if depth_charts_ip is not None and depth_charts_ip > 0:
        ratio = depth_charts_ip / max(projected_ip, 1)
        if ratio < 0.80:
            score -= 10.0
            factors.append(
                f"DC IP ({depth_charts_ip:.0f}) below blend ({projected_ip:.0f}): "
                "rotation uncertainty"
            )

    # 4. Injury risk: residual volume discount (excess over league-average
    # durability only; projections already price the average — see
    # residual_injury_discount).
    if il_prob and il_prob.get("p_event_ros") is not None:
        inj_discount = residual_injury_discount(
            p_event          = il_prob.get("p_event_ros"),
            missed_frac_mean = (il_prob.get("missed_frac_dist") or {}).get("mean"),
            window_fraction  = frac,
        )
    else:
        inj_discount = _injury_discount_fallback(injury_risk_score)
    if inj_discount < 1.0:
        pct_lost = round((1.0 - inj_discount) * 100, 1)
        factors.append(
            f"Injury risk ({injury_risk_score:.1f}/10): ~{pct_lost}% excess-risk "
            "IP discount (average durability already in projections)"
        )
        score -= (1.0 - inj_discount) * 60
    elif injury_risk_score >= 6.5:
        factors.append(
            f"Injury risk ({injury_risk_score:.1f}/10) elevated; projections "
            "already price average durability"
        )
    if injury_risk_score >= 6.5:
        score -= 6.0
    adjusted_ip *= inj_discount

    # 5. RP volatility penalty (RPs lose saves/holds roles mid-season more often)
    # Closers (confirmed saves role) get a reduced penalty vs. generic RPs.
    if is_rp:
        if is_closer:
            score -= 4.0
            factors.append("Closer: saves role can shift mid-season")
        else:
            score -= 8.0
            factors.append("RP role risk: saves/holds volatile mid-season")

    score = max(0.0, min(100.0, score))
    tier  = _score_to_tier(score)

    return PAConfidence(
        side             = "pitching",
        raw_ip           = projected_ip,
        adjusted_ip      = round(adjusted_ip, 1),
        confidence_score = round(score, 1),
        confidence_tier  = tier,
        factors          = factors,
    )


# ---------------------------------------------------------------------------
# Tier mapping
# ---------------------------------------------------------------------------

def _score_to_tier(score: float) -> str:
    if score >= 72:
        return "High"
    elif score >= 52:
        return "Moderate"
    elif score >= 35:
        return "Low"
    else:
        return "Speculative"


# ---------------------------------------------------------------------------
# Public convenience function
# ---------------------------------------------------------------------------

def assess_playing_time(
    side:             str,
    projected_pa:     Optional[int]   = None,
    projected_ip:     Optional[float] = None,
    avg_bat_order:    Optional[float] = None,
    gs:               Optional[int]   = None,
    g:                Optional[int]   = None,
    injury_risk_score: float          = 3.0,
    position:         Optional[str]   = None,
    season_fraction_remaining: float  = 1.0,
    il_prob:          Optional[dict]  = None,
) -> PAConfidence:
    """
    Route to the appropriate confidence assessor based on side.

    Args:
        side: "batting" or "pitching"
        season_fraction_remaining: fraction of the MLB season left (1.0 =
            full season). Pass < 1.0 when projected_pa/projected_ip are
            rest-of-season projections so volume tiers scale accordingly.
        il_prob: optional injury_model.il_probability() dict; enables the
            residual excess-risk injury discount (see residual_injury_discount).
        (all others match the respective assessor args)

    Returns:
        PAConfidence dataclass.
    """
    if side == "batting":
        return assess_batter_confidence(
            projected_pa      = projected_pa,
            avg_bat_order     = avg_bat_order,
            injury_risk_score = injury_risk_score,
            position          = position,
            season_fraction_remaining = season_fraction_remaining,
            il_prob           = il_prob,
        )
    else:
        return assess_pitcher_confidence(
            projected_ip      = projected_ip,
            gs                = gs,
            g                 = g,
            injury_risk_score = injury_risk_score,
            position          = position,
            season_fraction_remaining = season_fraction_remaining,
            il_prob           = il_prob,
        )


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== PA/IP Confidence Smoke Test ===\n")

    cases_bat = [
        ("Everyday CF, low risk",           600, None, 2.0, 3.0, "CF"),
        ("Platoon LF, moderate risk",        380, None, 6.5, 4.5, "LF"),
        ("Cleanup hitter, elevated injury",  520, None, 4.0, 6.2, "RF"),
        ("Catcher, high risk",               400, None, 7.0, 7.8, "C"),
        ("Bench bat",                        220, None, 8.5, 2.5, "DH"),
    ]
    print("BATTERS:")
    for desc, pa, bo_pa, bat_order, risk, pos in cases_bat:
        conf = assess_batter_confidence(pa, avg_bat_order=bat_order, injury_risk_score=risk, position=pos)
        print(f"  {desc:<40s}  PA: {pa}->{conf.adjusted_pa}  [{conf.confidence_tier}] ({conf.confidence_score})")
        for f in conf.factors:
            print(f"    - {f}")
    print()

    cases_pit = [
        ("Ace SP, low risk, 200 IP",     200.0, 32, 33, 1.5, "SP"),
        ("Mid-rotation SP, moderate",    170.0, 28, 31, 4.0, "SP"),
        ("High IP SP, high risk",        195.0, 30, 32, 7.2, "SP"),
        ("Closer, 70 IP",                 70.0,  0, 65, 3.0, "CL"),
        ("Fringe RP, volatile",           38.0,  2, 60, 5.0, "RP"),
    ]
    print("PITCHERS:")
    for desc, ip, gs, g, risk, pos in cases_pit:
        conf = assess_pitcher_confidence(ip, gs=gs, g=g, injury_risk_score=risk, position=pos)
        print(f"  {desc:<40s}  IP: {ip:.0f}->{conf.adjusted_ip}  [{conf.confidence_tier}] ({conf.confidence_score})")
        for f in conf.factors:
            print(f"    - {f}")
    print()
