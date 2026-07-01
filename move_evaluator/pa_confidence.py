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

The adjusted PA/IP feeds into the SGP delta calculation so that a player
with "High" injury risk doesn't show 600 PA of SGP value when they're
likely to miss 6 weeks.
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

# Injury risk discount: scale projected PA/IP down based on risk score
def _injury_pa_discount(risk_score: float) -> float:
    """
    Return a [0.65, 1.0] multiplier for projected PA/IP based on injury risk.

    Risk 0-2:  no discount
    Risk 3-4:  ~5% discount
    Risk 5-6:  ~12% discount
    Risk 7-8:  ~22% discount
    Risk 9-10: ~35% discount
    """
    if risk_score < 2.5:
        return 1.00
    elif risk_score < 4.5:
        return 0.95
    elif risk_score < 6.5:
        return 0.88
    elif risk_score < 8.0:
        return 0.78
    else:
        return 0.65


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

    # 4. Injury risk discount
    inj_discount = _injury_pa_discount(injury_risk_score)
    if inj_discount < 1.0:
        pct_lost = round((1.0 - inj_discount) * 100)
        factors.append(f"Injury risk ({injury_risk_score:.1f}/10): ~{pct_lost}% PA discount applied")
        score -= (1.0 - inj_discount) * 60  # scale to score points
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

    # 4. Injury risk
    inj_discount = _injury_pa_discount(injury_risk_score)
    if inj_discount < 1.0:
        pct_lost = round((1.0 - inj_discount) * 100)
        factors.append(
            f"Injury risk ({injury_risk_score:.1f}/10): ~{pct_lost}% IP discount applied"
        )
        score -= (1.0 - inj_discount) * 60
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
) -> PAConfidence:
    """
    Route to the appropriate confidence assessor based on side.

    Args:
        side: "batting" or "pitching"
        season_fraction_remaining: fraction of the MLB season left (1.0 =
            full season). Pass < 1.0 when projected_pa/projected_ip are
            rest-of-season projections so volume tiers scale accordingly.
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
        )
    else:
        return assess_pitcher_confidence(
            projected_ip      = projected_ip,
            gs                = gs,
            g                 = g,
            injury_risk_score = injury_risk_score,
            position          = position,
            season_fraction_remaining = season_fraction_remaining,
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
